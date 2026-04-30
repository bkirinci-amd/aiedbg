/*
 * Improved TCP proxy for aiedbg - Based on ResNet18 design
 * Usage: ./improved_proxy <listen_port> <remote_host> <remote_port>
 * Example: ./improved_proxy 15555 10.10.70.10 5555
 *
 * Key improvements:
 * - Fork-based process model (no threading issues)
 * - select() for reliable bidirectional I/O
 * - Proper signal handling and cleanup
 * - Connection timeouts and error recovery
 * - Resource leak protection
 */

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <sys/select.h>
#include <signal.h>
#include <sys/wait.h>
#include <time.h>

#define BUFFER_SIZE 4096
#define CONNECTION_TIMEOUT_SEC 30
#define IO_TIMEOUT_SEC 300  // 5 minutes for long debugging sessions

// Global variables for configuration
static const char* g_remote_host = NULL;
static int g_remote_port = 0;
static int g_listen_port = 0;

void cleanup_zombies(int signum) {
    // Clean up zombie child processes
    while (waitpid(-1, NULL, WNOHANG) > 0) {
        // Keep cleaning until no more zombies
    }
}

void setup_signal_handlers() {
    // Handle SIGCHLD to clean up zombie processes
    struct sigaction sa;
    sa.sa_handler = cleanup_zombies;
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = SA_RESTART | SA_NOCLDSTOP;
    sigaction(SIGCHLD, &sa, NULL);

    // Ignore SIGPIPE to handle broken pipes gracefully
    signal(SIGPIPE, SIG_IGN);
}

int create_connection_to_remote() {
    int remote_sock;
    struct sockaddr_in remote_addr;
    struct timeval timeout;

    // Create socket
    remote_sock = socket(AF_INET, SOCK_STREAM, 0);
    if (remote_sock < 0) {
        perror("socket (remote)");
        return -1;
    }

    // Set connection timeout
    timeout.tv_sec = CONNECTION_TIMEOUT_SEC;
    timeout.tv_usec = 0;
    if (setsockopt(remote_sock, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)) < 0) {
        perror("setsockopt SO_RCVTIMEO");
    }
    if (setsockopt(remote_sock, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)) < 0) {
        perror("setsockopt SO_SNDTIMEO");
    }

    // Setup remote address
    memset(&remote_addr, 0, sizeof(remote_addr));
    remote_addr.sin_family = AF_INET;
    remote_addr.sin_port = htons(g_remote_port);

    if (inet_pton(AF_INET, g_remote_host, &remote_addr.sin_addr) <= 0) {
        fprintf(stderr, "Invalid remote address: %s\n", g_remote_host);
        close(remote_sock);
        return -1;
    }

    // Connect to remote
    if (connect(remote_sock, (struct sockaddr*)&remote_addr, sizeof(remote_addr)) < 0) {
        fprintf(stderr, "Failed to connect to %s:%d - %s\n",
                g_remote_host, g_remote_port, strerror(errno));
        close(remote_sock);
        return -1;
    }

    printf("Connected to remote %s:%d\n", g_remote_host, g_remote_port);
    return remote_sock;
}

void handle_connection(int client_sock) {
    int remote_sock;
    char buffer[BUFFER_SIZE];
    int n, maxfd;
    fd_set readfds;
    struct timeval timeout;
    time_t last_activity = time(NULL);

    printf("Child process handling client connection\n");

    // Create connection to remote server
    remote_sock = create_connection_to_remote();
    if (remote_sock < 0) {
        fprintf(stderr, "Failed to connect to remote server\n");
        return;
    }

    maxfd = (client_sock > remote_sock) ? client_sock : remote_sock;

    // Main forwarding loop using select()
    while (1) {
        FD_ZERO(&readfds);
        FD_SET(client_sock, &readfds);
        FD_SET(remote_sock, &readfds);

        // Set select timeout for activity monitoring
        timeout.tv_sec = 30; // Check every 30 seconds
        timeout.tv_usec = 0;

        int activity = select(maxfd + 1, &readfds, NULL, NULL, &timeout);

        if (activity < 0) {
            if (errno == EINTR) continue; // Interrupted by signal
            perror("select");
            break;
        }

        if (activity == 0) {
            // Timeout - check if we should continue
            time_t now = time(NULL);
            if (now - last_activity > IO_TIMEOUT_SEC) {
                printf("Connection idle timeout after %d seconds\n", IO_TIMEOUT_SEC);
                break;
            }
            continue;
        }

        // Data from client -> remote server
        if (FD_ISSET(client_sock, &readfds)) {
            n = read(client_sock, buffer, BUFFER_SIZE);
            if (n <= 0) {
                if (n < 0) perror("read client_sock");
                printf("Client connection closed\n");
                break;
            }

            if (write(remote_sock, buffer, n) != n) {
                perror("write to remote_sock");
                break;
            }

            last_activity = time(NULL);
            printf("Forwarded %d bytes client->remote\n", n);
        }

        // Data from remote server -> client
        if (FD_ISSET(remote_sock, &readfds)) {
            n = read(remote_sock, buffer, BUFFER_SIZE);
            if (n <= 0) {
                if (n < 0) perror("read remote_sock");
                printf("Remote connection closed\n");
                break;
            }

            if (write(client_sock, buffer, n) != n) {
                perror("write to client_sock");
                break;
            }

            last_activity = time(NULL);
            printf("Forwarded %d bytes remote->client\n", n);
        }
    }

    printf("Connection handler exiting\n");
    close(remote_sock);
}

int create_listening_socket() {
    int listen_sock;
    struct sockaddr_in listen_addr;
    int opt = 1;

    // Create listening socket
    listen_sock = socket(AF_INET, SOCK_STREAM, 0);
    if (listen_sock < 0) {
        perror("socket (listen)");
        return -1;
    }

    // Allow immediate reuse of the port
    if (setsockopt(listen_sock, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt)) < 0) {
        perror("setsockopt SO_REUSEADDR");
        close(listen_sock);
        return -1;
    }

    // Setup listen address
    memset(&listen_addr, 0, sizeof(listen_addr));
    listen_addr.sin_family = AF_INET;
    listen_addr.sin_addr.s_addr = INADDR_ANY;
    listen_addr.sin_port = htons(g_listen_port);

    // Bind and listen
    if (bind(listen_sock, (struct sockaddr*)&listen_addr, sizeof(listen_addr)) < 0) {
        perror("bind");
        close(listen_sock);
        return -1;
    }

    if (listen(listen_sock, 16) < 0) {
        perror("listen");
        close(listen_sock);
        return -1;
    }

    printf("Improved proxy listening on port %d -> %s:%d\n",
           g_listen_port, g_remote_host, g_remote_port);
    printf("Process model: fork() + select() for reliability\n");
    fflush(stdout);

    return listen_sock;
}

int main(int argc, char* argv[]) {
    if (argc != 4) {
        fprintf(stderr, "Usage: %s <listen_port> <remote_host> <remote_port>\n", argv[0]);
        fprintf(stderr, "Example: %s 15555 10.10.70.10 5555\n", argv[0]);
        exit(1);
    }

    // Parse arguments
    g_listen_port = atoi(argv[1]);
    g_remote_host = argv[2];
    g_remote_port = atoi(argv[3]);

    if (g_listen_port <= 0 || g_listen_port > 65535) {
        fprintf(stderr, "Invalid listen port: %d\n", g_listen_port);
        exit(1);
    }

    if (g_remote_port <= 0 || g_remote_port > 65535) {
        fprintf(stderr, "Invalid remote port: %d\n", g_remote_port);
        exit(1);
    }

    printf("Starting improved aiedbg proxy...\n");
    printf("Listen port: %d\n", g_listen_port);
    printf("Remote: %s:%d\n", g_remote_host, g_remote_port);

    // Setup signal handlers
    setup_signal_handlers();

    // Create listening socket
    int listen_sock = create_listening_socket();
    if (listen_sock < 0) {
        exit(1);
    }

    // Main accept loop
    while (1) {
        struct sockaddr_in client_addr;
        socklen_t client_len = sizeof(client_addr);

        int client_sock = accept(listen_sock, (struct sockaddr*)&client_addr, &client_len);
        if (client_sock < 0) {
            if (errno == EINTR) continue; // Interrupted by signal
            perror("accept");
            continue;
        }

        printf("New connection from %s:%d\n",
               inet_ntoa(client_addr.sin_addr), ntohs(client_addr.sin_port));
        fflush(stdout);

        // Fork child process to handle connection
        pid_t pid = fork();
        if (pid < 0) {
            perror("fork");
            close(client_sock);
            continue;
        } else if (pid == 0) {
            // Child process - handle the connection
            close(listen_sock); // Child doesn't need listening socket
            handle_connection(client_sock);
            close(client_sock);
            printf("Child process exiting\n");
            exit(0);
        } else {
            // Parent process - continue accepting connections
            close(client_sock); // Parent doesn't need client socket
            printf("Forked child process %d for connection\n", pid);
        }
    }

    close(listen_sock);
    return 0;
}