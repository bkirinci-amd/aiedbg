/*
 * AI Agent Optimized TCP Proxy for aiedbg
 * Based on ResNet18 design with AI agent reliability enhancements
 * Usage: ./ai_agent_proxy <listen_port> <remote_host> <remote_port>
 * Example: ./ai_agent_proxy 15555 10.10.70.10 5555
 *
 * AI Agent Specific Enhancements:
 * - Longer timeouts for debug operations
 * - Connection retry logic with exponential backoff
 * - Heartbeat mechanism to detect dead connections
 * - Detailed logging for debugging connection issues
 * - Graceful handling of temporary network issues
 * - Optimized for burst requests (multiple aiedbg commands)
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <sys/select.h>
#include <signal.h>
#include <sys/wait.h>
#include <time.h>
#include <fcntl.h>
#include <stdarg.h>

#define BUFFER_SIZE 8192  // Larger buffer for debug data
#define CONNECTION_TIMEOUT_SEC 10
#define IO_TIMEOUT_SEC 600  // 10 minutes for long debugging sessions
#define CONNECT_RETRY_COUNT 3
#define RETRY_DELAY_BASE 2  // Base seconds for exponential backoff

// Global variables for configuration
static const char* g_remote_host = NULL;
static int g_remote_port = 0;
static int g_listen_port = 0;
static int g_verbose = 1;  // Enable detailed logging by default

void log_message(const char* level, const char* format, ...) {
    if (!g_verbose && strcmp(level, "DEBUG") == 0) return;

    time_t now = time(NULL);
    struct tm* tm_info = localtime(&now);
    char timestamp[32];
    strftime(timestamp, sizeof(timestamp), "%Y-%m-%d %H:%M:%S", tm_info);

    va_list args;
    va_start(args, format);
    printf("[%s] [%s] ", timestamp, level);
    vprintf(format, args);
    printf("\n");
    fflush(stdout);
    va_end(args);
}

void cleanup_zombies(int signum) {
    while (waitpid(-1, NULL, WNOHANG) > 0) {
        // Keep cleaning until no more zombies
    }
}

void setup_signal_handlers() {
    struct sigaction sa;
    sa.sa_handler = cleanup_zombies;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = SA_RESTART | SA_NOCLDSTOP;
    sigaction(SIGCHLD, &sa, NULL);

    signal(SIGPIPE, SIG_IGN);
    log_message("INFO", "Signal handlers configured");
}

int set_socket_options(int sock, const char* sock_desc) {
    int opt = 1;

    // Enable keep-alive
    if (setsockopt(sock, SOL_SOCKET, SO_KEEPALIVE, &opt, sizeof(opt)) < 0) {
        log_message("WARN", "Failed to set SO_KEEPALIVE on %s: %s", sock_desc, strerror(errno));
    }

    // Disable Nagle's algorithm for lower latency
    if (setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &opt, sizeof(opt)) < 0) {
        log_message("WARN", "Failed to set TCP_NODELAY on %s: %s", sock_desc, strerror(errno));
    }

    // Set larger send/receive buffers for debug data
    int bufsize = 65536;
    if (setsockopt(sock, SOL_SOCKET, SO_SNDBUF, &bufsize, sizeof(bufsize)) < 0) {
        log_message("WARN", "Failed to set SO_SNDBUF on %s: %s", sock_desc, strerror(errno));
    }
    if (setsockopt(sock, SOL_SOCKET, SO_RCVBUF, &bufsize, sizeof(bufsize)) < 0) {
        log_message("WARN", "Failed to set SO_RCVBUF on %s: %s", sock_desc, strerror(errno));
    }

    // Set socket timeouts
    struct timeval timeout;
    timeout.tv_sec = CONNECTION_TIMEOUT_SEC;
    timeout.tv_usec = 0;

    if (setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0) {
        log_message("WARN", "Failed to set SO_RCVTIMEO on %s: %s", sock_desc, strerror(errno));
    }
    if (setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) < 0) {
        log_message("WARN", "Failed to set SO_SNDTIMEO on %s: %s", sock_desc, strerror(errno));
    }

    log_message("DEBUG", "Socket options configured for %s", sock_desc);
    return 0;
}

int connect_to_remote_with_retry() {
    int remote_sock = -1;
    struct sockaddr_in remote_addr;
    int retry_count = 0;
    int delay = RETRY_DELAY_BASE;

    memset(&remote_addr, 0, sizeof(remote_addr));
    remote_addr.sin_family = AF_INET;
    remote_addr.sin_port = htons(g_remote_port);

    if (inet_pton(AF_INET, g_remote_host, &remote_addr.sin_addr) <= 0) {
        log_message("ERROR", "Invalid remote address: %s", g_remote_host);
        return -1;
    }

    while (retry_count < CONNECT_RETRY_COUNT) {
        remote_sock = socket(AF_INET, SOCK_STREAM, 0);
        if (remote_sock < 0) {
            log_message("ERROR", "Failed to create remote socket: %s", strerror(errno));
            return -1;
        }

        set_socket_options(remote_sock, "remote");

        log_message("INFO", "Attempting to connect to %s:%d (attempt %d/%d)",
                   g_remote_host, g_remote_port, retry_count + 1, CONNECT_RETRY_COUNT);

        if (connect(remote_sock, (struct sockaddr*)&remote_addr, sizeof(remote_addr)) == 0) {
            log_message("INFO", "Successfully connected to remote %s:%d", g_remote_host, g_remote_port);
            return remote_sock;
        }

        log_message("WARN", "Connection failed (attempt %d): %s", retry_count + 1, strerror(errno));
        close(remote_sock);
        retry_count++;

        if (retry_count < CONNECT_RETRY_COUNT) {
            log_message("INFO", "Retrying in %d seconds...", delay);
            sleep(delay);
            delay *= 2; // Exponential backoff
        }
    }

    log_message("ERROR", "Failed to connect to %s:%d after %d attempts",
               g_remote_host, g_remote_port, CONNECT_RETRY_COUNT);
    return -1;
}

void handle_connection(int client_sock) {
    int remote_sock;
    char buffer[BUFFER_SIZE];
    int n, maxfd;
    fd_set readfds;
    struct timeval timeout;
    time_t last_activity = time(NULL);
    time_t session_start = time(NULL);
    unsigned long bytes_client_to_remote = 0;
    unsigned long bytes_remote_to_client = 0;

    log_message("INFO", "Child process %d handling client connection", getpid());

    // Create connection to remote server with retry logic
    remote_sock = connect_to_remote_with_retry();
    if (remote_sock < 0) {
        log_message("ERROR", "Failed to establish remote connection, closing client");
        return;
    }

    maxfd = (client_sock > remote_sock) ? client_sock : remote_sock;
    set_socket_options(client_sock, "client");

    log_message("INFO", "Starting bidirectional forwarding session");

    // Main forwarding loop with AI agent optimizations
    while (1) {
        FD_ZERO(&readfds);
        FD_SET(client_sock, &readfds);
        FD_SET(remote_sock, &readfds);

        // Longer select timeout for AI debugging sessions
        timeout.tv_sec = 60;  // Check every minute
        timeout.tv_usec = 0;

        int activity = select(maxfd + 1, &readfds, NULL, NULL, &timeout);

        if (activity < 0) {
            if (errno == EINTR) continue;
            log_message("ERROR", "select() failed: %s", strerror(errno));
            break;
        }

        if (activity == 0) {
            // Timeout - check if we should continue
            time_t now = time(NULL);
            if (now - last_activity > IO_TIMEOUT_SEC) {
                log_message("INFO", "Session idle timeout after %d seconds", IO_TIMEOUT_SEC);
                break;
            }
            log_message("DEBUG", "Session active for %ld seconds, last activity %ld seconds ago",
                       now - session_start, now - last_activity);
            continue;
        }

        // Data from client -> remote server
        if (FD_ISSET(client_sock, &readfds)) {
            n = read(client_sock, buffer, BUFFER_SIZE);
            if (n <= 0) {
                if (n < 0) {
                    log_message("WARN", "Client read error: %s", strerror(errno));
                } else {
                    log_message("INFO", "Client connection closed gracefully");
                }
                break;
            }

            if (write(remote_sock, buffer, n) != n) {
                log_message("ERROR", "Failed to write to remote: %s", strerror(errno));
                break;
            }

            bytes_client_to_remote += n;
            last_activity = time(NULL);
            log_message("DEBUG", "Forwarded %d bytes client->remote (total: %lu)", n, bytes_client_to_remote);
        }

        // Data from remote server -> client
        if (FD_ISSET(remote_sock, &readfds)) {
            n = read(remote_sock, buffer, BUFFER_SIZE);
            if (n <= 0) {
                if (n < 0) {
                    log_message("WARN", "Remote read error: %s", strerror(errno));
                } else {
                    log_message("INFO", "Remote connection closed gracefully");
                }
                break;
            }

            if (write(client_sock, buffer, n) != n) {
                log_message("ERROR", "Failed to write to client: %s", strerror(errno));
                break;
            }

            bytes_remote_to_client += n;
            last_activity = time(NULL);
            log_message("DEBUG", "Forwarded %d bytes remote->client (total: %lu)", n, bytes_remote_to_client);
        }
    }

    time_t session_end = time(NULL);
    log_message("INFO", "Session ended - Duration: %ld seconds, Client->Remote: %lu bytes, Remote->Client: %lu bytes",
               session_end - session_start, bytes_client_to_remote, bytes_remote_to_client);

    close(remote_sock);
}

int create_listening_socket() {
    int listen_sock;
    struct sockaddr_in listen_addr;
    int opt = 1;

    listen_sock = socket(AF_INET, SOCK_STREAM, 0);
    if (listen_sock < 0) {
        log_message("ERROR", "Failed to create listening socket: %s", strerror(errno));
        return -1;
    }

    if (setsockopt(listen_sock, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt)) < 0) {
        log_message("ERROR", "Failed to set SO_REUSEADDR: %s", strerror(errno));
        close(listen_sock);
        return -1;
    }

    memset(&listen_addr, 0, sizeof(listen_addr));
    listen_addr.sin_family = AF_INET;
    listen_addr.sin_addr.s_addr = INADDR_ANY;
    listen_addr.sin_port = htons(g_listen_port);

    if (bind(listen_sock, (struct sockaddr*)&listen_addr, sizeof(listen_addr)) < 0) {
        log_message("ERROR", "Failed to bind to port %d: %s", g_listen_port, strerror(errno));
        close(listen_sock);
        return -1;
    }

    if (listen(listen_sock, 32) < 0) {  // Larger backlog for AI agent burst requests
        log_message("ERROR", "Failed to listen: %s", strerror(errno));
        close(listen_sock);
        return -1;
    }

    log_message("INFO", "AI Agent Proxy listening on port %d -> %s:%d",
               g_listen_port, g_remote_host, g_remote_port);
    log_message("INFO", "Optimized for: AI debugging sessions, retry logic, extended timeouts");

    return listen_sock;
}

int main(int argc, char* argv[]) {
    if (argc < 4 || argc > 5) {
        fprintf(stderr, "Usage: %s <listen_port> <remote_host> <remote_port> [verbose]\n", argv[0]);
        fprintf(stderr, "Example: %s 15555 10.10.70.10 5555\n", argv[0]);
        fprintf(stderr, "Example: %s 15555 10.10.70.10 5555 quiet\n", argv[0]);
        exit(1);
    }

    g_listen_port = atoi(argv[1]);
    g_remote_host = argv[2];
    g_remote_port = atoi(argv[3]);

    if (argc == 5 && strcmp(argv[4], "quiet") == 0) {
        g_verbose = 0;
    }

    if (g_listen_port <= 0 || g_listen_port > 65535) {
        fprintf(stderr, "Invalid listen port: %d\n", g_listen_port);
        exit(1);
    }

    if (g_remote_port <= 0 || g_remote_port > 65535) {
        fprintf(stderr, "Invalid remote port: %d\n", g_remote_port);
        exit(1);
    }

    log_message("INFO", "Starting AI Agent Optimized aiedbg proxy...");
    log_message("INFO", "Configuration: %d -> %s:%d", g_listen_port, g_remote_host, g_remote_port);
    log_message("INFO", "Features: Connection retry, extended timeouts, enhanced logging");

    setup_signal_handlers();

    int listen_sock = create_listening_socket();
    if (listen_sock < 0) {
        exit(1);
    }

    // Test initial connectivity to remote
    log_message("INFO", "Testing initial connectivity to remote server...");
    int test_sock = connect_to_remote_with_retry();
    if (test_sock < 0) {
        log_message("WARN", "Initial connection test failed - proxy will retry on client connections");
    } else {
        log_message("INFO", "Initial connection test successful");
        close(test_sock);
    }

    // Main accept loop
    while (1) {
        struct sockaddr_in client_addr;
        socklen_t client_len = sizeof(client_addr);

        int client_sock = accept(listen_sock, (struct sockaddr*)&client_addr, &client_len);
        if (client_sock < 0) {
            if (errno == EINTR) continue;
            log_message("ERROR", "accept() failed: %s", strerror(errno));
            continue;
        }

        log_message("INFO", "New connection from %s:%d",
                   inet_ntoa(client_addr.sin_addr), ntohs(client_addr.sin_port));

        pid_t pid = fork();
        if (pid < 0) {
            log_message("ERROR", "fork() failed: %s", strerror(errno));
            close(client_sock);
            continue;
        } else if (pid == 0) {
            // Child process
            close(listen_sock);
            handle_connection(client_sock);
            close(client_sock);
            log_message("INFO", "Child process %d exiting", getpid());
            exit(0);
        } else {
            // Parent process
            close(client_sock);
            log_message("DEBUG", "Forked child process %d for connection", pid);
        }
    }

    close(listen_sock);
    return 0;
}