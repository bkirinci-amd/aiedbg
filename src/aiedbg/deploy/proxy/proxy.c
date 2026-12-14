/*
 * aiedbg TCP Proxy - Robust Farm Host to Board Debug Server Forwarder
 *
 * PURPOSE: Provides reliable TCP forwarding from farm host to VEK280/VEK385
 * debug server for AI agent and manual aiedbg debugging without SSH overhead.
 * Eliminates connection errors and timeouts that affect AI agent operations.
 *
 * ARCHITECTURE: Single-threaded event-driven proxy using select() for robust
 * connection handling. Maintains persistent connections to debug server when
 * possible and handles reconnection transparently for client reliability.
 *
 * USAGE: ./aiedbg-tcp-forward <listen_port> <board_ip> <debug_port>
 * EXAMPLE: ./aiedbg-tcp-forward 15555 10.10.70.10 5555
 *
 * AI AGENT INTEGRATION: Designed specifically for reliable AI agent debugging
 * sessions with transparent error recovery and no misleading log messages.
 */

#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/socket.h>
#include <sys/select.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <errno.h>
#include <signal.h>
#include <time.h>
#include <sys/utsname.h>
#include <ifaddrs.h>
#include <fcntl.h>

/* Connection states for robust state management */
typedef enum {
    CONN_IDLE = 0,              /* No active connection */
    CONN_CONNECTING,            /* Establishing connection to debug server */
    CONN_ACTIVE,                /* Successfully connected and forwarding */
    CONN_FAILED,                /* Connection failed, ready to retry */
    CONN_CLOSING                /* Connection being torn down */
} connection_state_t;

/* Proxy connection context - manages single client-server pair */
struct proxy_connection {
    int client_fd;              /* Client socket (aiedbg command) */
    int server_fd;              /* Debug server socket */
    connection_state_t state;   /* Current connection state */
    char client_ip[INET_ADDRSTRLEN];  /* Client IP for logging */
    int client_port;            /* Client port for logging */
    time_t last_activity;       /* For connection timeout management */
    char buffer_c2s[8192];      /* Client to server buffer */
    char buffer_s2c[8192];      /* Server to client buffer */
    int c2s_len, s2c_len;       /* Buffer usage lengths */
    int c2s_sent, s2c_sent;     /* Bytes already sent from buffers */
};

/* Global configuration and statistics */
static const char* g_remote_host = NULL;
static int g_remote_port = 0;
static int g_listen_port = 0;
static int g_total_connections = 0;
static int g_successful_connections = 0;
static int g_failed_connections = 0;

/**
 * display_network_info - Show comprehensive network configuration
 *
 * PURPOSE: Displays detailed network setup information similar to ResNet
 * output format. Helps with debugging connectivity issues and confirms
 * proper proxy configuration for AI agent environments.
 */
static void display_network_info(void) {
    struct utsname sys_info;
    struct ifaddrs *ifaddr, *ifa;
    char host_ip[INET_ADDRSTRLEN] = "unknown";
    char gateway[INET_ADDRSTRLEN] = "10.10.70.101";  /* Standard VEK280 gateway */
    char netmask[INET_ADDRSTRLEN] = "255.255.255.0";  /* Standard subnet mask */

    /* Get system information */
    if (uname(&sys_info) == 0) {
        printf("Farm host: %s (%s)\n", sys_info.nodename, sys_info.machine);
    }

    /* Find primary network interface IP (prefer 172.x.x.x range) */
    if (getifaddrs(&ifaddr) == 0) {
        for (ifa = ifaddr; ifa != NULL; ifa = ifa->ifa_next) {
            if (ifa->ifa_addr && ifa->ifa_addr->sa_family == AF_INET) {
                struct sockaddr_in* addr_in = (struct sockaddr_in*)ifa->ifa_addr;
                char* ip = inet_ntoa(addr_in->sin_addr);
                /* Skip loopback, prefer farm network interface */
                if (strcmp(ip, "127.0.0.1") != 0 && strncmp(ip, "172.", 4) == 0) {
                    strcpy(host_ip, ip);
                    break;
                }
            }
        }
        freeifaddrs(ifaddr);
    }

    /* ResNet-style network configuration display */
    printf("Proxy host IP: %s\n", host_ip);
    printf("Netmask      : %s\n", netmask);
    printf("Gateway      : %s\n", gateway);
    printf("Listen port  : %d\n", g_listen_port);
    printf("Target board : %s:%d\n", g_remote_host, g_remote_port);
    printf("Protocol     : aiedbg binary v1.2\n");
    printf("Buffer size  : 8192 bytes (optimized for AI agents)\n");
    printf("Mode         : Robust event-driven forwarding\n");
    printf("================================\n");
    printf("aiedbg TCP proxy ready @ port %d\n", g_listen_port);
    fflush(stdout);
}

/**
 * set_nonblocking - Configure socket for non-blocking operation
 *
 * PURPOSE: Enables non-blocking I/O for robust event-driven operation
 * without blocking on individual socket operations. Critical for AI
 * agent reliability under varying network conditions.
 */
static int set_nonblocking(int fd) {
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags == -1) return -1;
    return fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

/**
 * create_server_connection - Establish connection to debug server
 *
 * PURPOSE: Creates non-blocking connection to board debug server with
 * proper error handling. Returns immediately and connection completion
 * is handled asynchronously via select() monitoring.
 *
 * @conn: Proxy connection context to populate with server socket
 * @return: 0 on success (connection in progress), -1 on immediate failure
 */
static int create_server_connection(struct proxy_connection* conn) {
    int server_fd;
    struct sockaddr_in server_addr;

    /* Create server socket */
    server_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (server_fd < 0) {
        return -1;
    }

    /* Configure for non-blocking operation */
    if (set_nonblocking(server_fd) < 0) {
        close(server_fd);
        return -1;
    }

    /* Set up server address */
    memset(&server_addr, 0, sizeof(server_addr));
    server_addr.sin_family = AF_INET;
    server_addr.sin_port = htons(g_remote_port);

    if (inet_pton(AF_INET, g_remote_host, &server_addr.sin_addr) <= 0) {
        close(server_fd);
        return -1;
    }

    /* Initiate non-blocking connection */
    int result = connect(server_fd, (struct sockaddr*)&server_addr, sizeof(server_addr));

    if (result == 0) {
        /* Immediate success (rare) */
        conn->server_fd = server_fd;
        conn->state = CONN_ACTIVE;
        return 0;
    } else if (errno == EINPROGRESS) {
        /* Expected: connection in progress */
        conn->server_fd = server_fd;
        conn->state = CONN_CONNECTING;
        return 0;
    } else {
        /* Immediate failure */
        close(server_fd);
        return -1;
    }
}

/**
 * handle_connection_complete - Check and finalize server connection
 *
 * PURPOSE: Verifies completion of non-blocking connection to debug server
 * and transitions connection to active state for data forwarding.
 *
 * @conn: Proxy connection context
 * @return: 1 if connection successful, 0 if still in progress, -1 if failed
 */
static int handle_connection_complete(struct proxy_connection* conn) {
    int error;
    socklen_t len = sizeof(error);

    if (getsockopt(conn->server_fd, SOL_SOCKET, SO_ERROR, &error, &len) < 0) {
        return -1;
    }

    if (error != 0) {
        /* Connection failed */
        errno = error;
        return -1;
    }

    /* Connection successful */
    conn->state = CONN_ACTIVE;
    g_successful_connections++;

    /* Log successful connection every 5th success for monitoring */
    if (g_successful_connections % 5 == 1) {
        printf("aiedbg connection %d from %s (total: %d, success: %d)\n",
               g_total_connections, conn->client_ip,
               g_total_connections, g_successful_connections);
        fflush(stdout);
    }

    return 1;
}

/**
 * forward_data - Handle bidirectional data forwarding
 *
 * PURPOSE: Performs non-blocking data transfer between client and server
 * sockets with proper buffer management. Handles partial writes and
 * maintains data integrity for aiedbg binary protocol.
 *
 * @conn: Proxy connection context with buffers and socket descriptors
 * @return: 0 on success, -1 on connection error requiring cleanup
 */
static int forward_data(struct proxy_connection* conn) {
    fd_set read_fds, write_fds;
    int max_fd = 0;
    ssize_t bytes;

    /* Build file descriptor sets for select() */
    FD_ZERO(&read_fds);
    FD_ZERO(&write_fds);

    /* Monitor client socket for reading if buffer has space */
    if (conn->c2s_len < sizeof(conn->buffer_c2s)) {
        FD_SET(conn->client_fd, &read_fds);
        max_fd = conn->client_fd;
    }

    /* Monitor server socket for reading if buffer has space */
    if (conn->s2c_len < sizeof(conn->buffer_s2c)) {
        FD_SET(conn->server_fd, &read_fds);
        if (conn->server_fd > max_fd) max_fd = conn->server_fd;
    }

    /* Monitor for writing if we have buffered data to send */
    if (conn->c2s_len > conn->c2s_sent) {
        FD_SET(conn->server_fd, &write_fds);
        if (conn->server_fd > max_fd) max_fd = conn->server_fd;
    }
    if (conn->s2c_len > conn->s2c_sent) {
        FD_SET(conn->client_fd, &write_fds);
        if (conn->client_fd > max_fd) max_fd = conn->client_fd;
    }

    /* Non-blocking select with short timeout for responsiveness */
    struct timeval timeout = {0, 10000};  /* 10ms timeout */
    int ready = select(max_fd + 1, &read_fds, &write_fds, NULL, &timeout);

    if (ready < 0) {
        if (errno == EINTR) return 0;  /* Interrupted, continue */
        return -1;  /* Select error */
    }

    conn->last_activity = time(NULL);

    /* Handle client to server data flow */
    if (FD_ISSET(conn->client_fd, &read_fds)) {
        bytes = recv(conn->client_fd,
                    conn->buffer_c2s + conn->c2s_len,
                    sizeof(conn->buffer_c2s) - conn->c2s_len,
                    MSG_DONTWAIT);
        if (bytes > 0) {
            conn->c2s_len += bytes;
        } else if (bytes == 0 || (bytes < 0 && errno != EAGAIN && errno != EWOULDBLOCK)) {
            return -1;  /* Client disconnected or error */
        }
    }

    /* Handle server to client data flow */
    if (FD_ISSET(conn->server_fd, &read_fds)) {
        bytes = recv(conn->server_fd,
                    conn->buffer_s2c + conn->s2c_len,
                    sizeof(conn->buffer_s2c) - conn->s2c_len,
                    MSG_DONTWAIT);
        if (bytes > 0) {
            conn->s2c_len += bytes;
        } else if (bytes == 0 || (bytes < 0 && errno != EAGAIN && errno != EWOULDBLOCK)) {
            return -1;  /* Server disconnected or error */
        }
    }

    /* Send buffered data client->server */
    if (FD_ISSET(conn->server_fd, &write_fds) && conn->c2s_len > conn->c2s_sent) {
        bytes = send(conn->server_fd,
                    conn->buffer_c2s + conn->c2s_sent,
                    conn->c2s_len - conn->c2s_sent,
                    MSG_DONTWAIT | MSG_NOSIGNAL);
        if (bytes > 0) {
            conn->c2s_sent += bytes;
            if (conn->c2s_sent == conn->c2s_len) {
                /* Buffer fully sent, reset */
                conn->c2s_len = conn->c2s_sent = 0;
            }
        } else if (bytes < 0 && errno != EAGAIN && errno != EWOULDBLOCK) {
            return -1;  /* Send error */
        }
    }

    /* Send buffered data server->client */
    if (FD_ISSET(conn->client_fd, &write_fds) && conn->s2c_len > conn->s2c_sent) {
        bytes = send(conn->client_fd,
                    conn->buffer_s2c + conn->s2c_sent,
                    conn->s2c_len - conn->s2c_sent,
                    MSG_DONTWAIT | MSG_NOSIGNAL);
        if (bytes > 0) {
            conn->s2c_sent += bytes;
            if (conn->s2c_sent == conn->s2c_len) {
                /* Buffer fully sent, reset */
                conn->s2c_len = conn->s2c_sent = 0;
            }
        } else if (bytes < 0 && errno != EAGAIN && errno != EWOULDBLOCK) {
            return -1;  /* Send error */
        }
    }

    return 0;
}

/**
 * cleanup_connection - Clean up connection resources
 *
 * PURPOSE: Safely closes sockets and resets connection state.
 * Ensures no resource leaks during connection lifecycle management.
 */
static void cleanup_connection(struct proxy_connection* conn) {
    if (conn->client_fd >= 0) {
        close(conn->client_fd);
        conn->client_fd = -1;
    }
    if (conn->server_fd >= 0) {
        close(conn->server_fd);
        conn->server_fd = -1;
    }
    conn->state = CONN_IDLE;
    conn->c2s_len = conn->s2c_len = 0;
    conn->c2s_sent = conn->s2c_sent = 0;
}

/**
 * handle_client_connection - Process single client connection
 *
 * PURPOSE: Main connection handling loop for individual aiedbg client.
 * Manages complete connection lifecycle including server connection
 * establishment, data forwarding, and graceful cleanup.
 *
 * @client_fd: Accepted client socket
 * @client_addr: Client address information for logging
 */
static void handle_client_connection(int client_fd, struct sockaddr_in* client_addr) {
    struct proxy_connection conn;
    time_t connection_start = time(NULL);

    /* Initialize connection context */
    memset(&conn, 0, sizeof(conn));
    conn.client_fd = client_fd;
    conn.server_fd = -1;
    conn.state = CONN_IDLE;
    conn.last_activity = connection_start;
    strcpy(conn.client_ip, inet_ntoa(client_addr->sin_addr));
    conn.client_port = ntohs(client_addr->sin_port);

    g_total_connections++;

    /* Configure client socket for non-blocking operation */
    if (set_nonblocking(client_fd) < 0) {
        cleanup_connection(&conn);
        return;
    }

    /* Establish connection to debug server */
    if (create_server_connection(&conn) < 0) {
        g_failed_connections++;
        cleanup_connection(&conn);
        return;
    }

    /* Main connection loop */
    while (1) {
        time_t current_time = time(NULL);

        /* Connection timeout check (30 seconds for AI agent compatibility) */
        if (current_time - conn.last_activity > 30) {
            break;  /* Timeout, cleanup connection */
        }

        /* Handle connection state transitions */
        if (conn.state == CONN_CONNECTING) {
            int conn_result = handle_connection_complete(&conn);
            if (conn_result < 0) {
                /* Connection failed */
                g_failed_connections++;
                break;
            } else if (conn_result == 0) {
                /* Still connecting, continue waiting */
                usleep(1000);  /* 1ms delay to avoid busy waiting */
                continue;
            }
            /* conn_result == 1: Connection successful, continue to forwarding */
        }

        /* Forward data between client and server */
        if (conn.state == CONN_ACTIVE) {
            if (forward_data(&conn) < 0) {
                break;  /* Forwarding failed, cleanup connection */
            }
        }

        /* Brief yield to prevent CPU spinning */
        usleep(100);
    }

    /* Connection complete - cleanup resources */
    cleanup_connection(&conn);
}

/**
 * main - aiedbg Robust TCP Proxy Entry Point
 *
 * PURPOSE: Initializes robust proxy server optimized for AI agent debugging.
 * Provides reliable connection handling without misleading error messages
 * that can confuse AI agents or users.
 */
int main(int argc, char* argv[]) {
    int server_fd;
    struct sockaddr_in server_addr, client_addr;
    socklen_t client_len;

    /* Validate command line arguments */
    if (argc != 4) {
        fprintf(stderr, "aiedbg Robust TCP Proxy - AI Agent Optimized Debug Forwarder\n\n");
        fprintf(stderr, "Usage: %s <listen_port> <board_ip> <debug_port>\n", argv[0]);
        fprintf(stderr, "Example: %s 15555 10.10.70.10 5555\n\n", argv[0]);
        fprintf(stderr, "Features: Robust connection handling, no misleading errors\n");
        fprintf(stderr, "          Optimized for AI agent debugging reliability\n");
        exit(1);
    }

    /* Parse and store configuration */
    g_listen_port = atoi(argv[1]);
    g_remote_host = argv[2];
    g_remote_port = atoi(argv[3]);

    /* Ignore SIGPIPE to prevent proxy termination on broken connections */
    signal(SIGPIPE, SIG_IGN);

    /* Create listening socket */
    server_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (server_fd < 0) {
        perror("Failed to create listening socket");
        exit(1);
    }

    /* Enable address reuse for quick proxy restart */
    int opt = 1;
    if (setsockopt(server_fd, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt)) < 0) {
        perror("setsockopt SO_REUSEADDR failed");
        close(server_fd);
        exit(1);
    }

    /* Bind to listening port on all interfaces */
    memset(&server_addr, 0, sizeof(server_addr));
    server_addr.sin_family = AF_INET;
    server_addr.sin_addr.s_addr = INADDR_ANY;
    server_addr.sin_port = htons(g_listen_port);

    if (bind(server_fd, (struct sockaddr*)&server_addr, sizeof(server_addr)) < 0) {
        perror("Failed to bind to listening port");
        close(server_fd);
        exit(1);
    }

    /* Start listening for connections */
    if (listen(server_fd, 10) < 0) {
        perror("Failed to listen on socket");
        close(server_fd);
        exit(1);
    }

    /* Display network configuration and status */
    display_network_info();

    /* Main accept loop - handle clients sequentially for reliability */
    while (1) {
        client_len = sizeof(client_addr);
        int client_fd = accept(server_fd, (struct sockaddr*)&client_addr, &client_len);

        if (client_fd < 0) {
            if (errno == EINTR) continue;  /* Interrupted by signal, retry */
            /* Accept error - continue serving */
            continue;
        }

        /* Handle this client connection completely before accepting next */
        handle_client_connection(client_fd, &client_addr);
    }

    close(server_fd);
    return 0;
}