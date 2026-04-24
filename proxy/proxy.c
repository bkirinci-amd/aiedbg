/*
 * Simple TCP proxy - ResNet style
 * Usage: ./proxy <listen_port> <remote_host> <remote_port>
 * Example: ./proxy 15555 10.10.70.10 5555
 *
 * Each accepted client is handled in a dedicated pthread (no fork+threads in
 * one child process — that pattern was prone to immediate RST on clients).
 */

#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <pthread.h>
#include <errno.h>
#include <signal.h>

struct relay_info {
    int client_fd;
    int remote_fd;
    int* connection_closed;
    pthread_mutex_t* close_mutex;
};

struct connection_context {
    int client_fd;
    int remote_fd;
    int connection_closed;
    pthread_mutex_t close_mutex;
};

struct worker_args {
    int client_fd;
    const char* remote_host;
    int remote_port;
};

void* forward_data(void* arg) {
    struct relay_info* info = (struct relay_info*)arg;
    char buffer[4096];
    ssize_t bytes;

    while ((bytes = recv(info->client_fd, buffer, sizeof(buffer), 0)) > 0) {
#ifdef MSG_NOSIGNAL
        ssize_t sent = send(info->remote_fd, buffer, bytes, MSG_NOSIGNAL);
#else
        ssize_t sent = send(info->remote_fd, buffer, bytes, 0);
#endif
        if (sent != bytes) {
            perror("send failed");
            break;
        }
    }

    pthread_mutex_lock(info->close_mutex);
    if (!(*info->connection_closed)) {
        close(info->client_fd);
        close(info->remote_fd);
        *info->connection_closed = 1;
    }
    pthread_mutex_unlock(info->close_mutex);

    free(info);
    return NULL;
}

static void handle_connection(int client_fd, const char* remote_host, int remote_port) {
    int remote_fd;
    struct sockaddr_in remote_addr;
    pthread_t thread1, thread2;

    remote_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (remote_fd < 0) {
        perror("remote socket creation failed");
        close(client_fd);
        return;
    }

    memset(&remote_addr, 0, sizeof(remote_addr));
    remote_addr.sin_family = AF_INET;
    remote_addr.sin_port = htons(remote_port);

    if (inet_pton(AF_INET, remote_host, &remote_addr.sin_addr) <= 0) {
        perror("invalid remote address");
        close(client_fd);
        close(remote_fd);
        return;
    }

    if (connect(remote_fd, (struct sockaddr*)&remote_addr, sizeof(remote_addr)) < 0) {
        perror("connect to remote failed");
        close(client_fd);
        close(remote_fd);
        return;
    }

    struct connection_context* ctx = malloc(sizeof(struct connection_context));
    if (!ctx) {
        perror("malloc failed for connection context");
        close(client_fd);
        close(remote_fd);
        return;
    }

    ctx->client_fd = client_fd;
    ctx->remote_fd = remote_fd;
    ctx->connection_closed = 0;
    pthread_mutex_init(&ctx->close_mutex, NULL);

    struct relay_info* info1 = malloc(sizeof(struct relay_info));
    struct relay_info* info2 = malloc(sizeof(struct relay_info));

    if (!info1 || !info2) {
        perror("malloc failed for relay info");
        free(ctx);
        free(info1);
        free(info2);
        close(client_fd);
        close(remote_fd);
        return;
    }

    info1->client_fd = client_fd;
    info1->remote_fd = remote_fd;
    info1->connection_closed = &ctx->connection_closed;
    info1->close_mutex = &ctx->close_mutex;

    info2->client_fd = remote_fd;
    info2->remote_fd = client_fd;
    info2->connection_closed = &ctx->connection_closed;
    info2->close_mutex = &ctx->close_mutex;

    if (pthread_create(&thread1, NULL, forward_data, info1) != 0 ||
        pthread_create(&thread2, NULL, forward_data, info2) != 0) {
        perror("pthread_create failed");
        free(ctx);
        free(info1);
        free(info2);
        close(client_fd);
        close(remote_fd);
        return;
    }

    pthread_join(thread1, NULL);
    pthread_join(thread2, NULL);
    pthread_mutex_destroy(&ctx->close_mutex);
    free(ctx);
}

static void* connection_worker(void* arg) {
    struct worker_args* wa = (struct worker_args*)arg;
    signal(SIGPIPE, SIG_IGN);
    handle_connection(wa->client_fd, wa->remote_host, wa->remote_port);
    free(wa);
    return NULL;
}

int main(int argc, char* argv[]) {
    if (argc != 4) {
        fprintf(stderr, "Usage: %s <listen_port> <remote_host> <remote_port>\n", argv[0]);
        fprintf(stderr, "Example: %s 15555 10.10.70.10 5555\n", argv[0]);
        exit(1);
    }

    signal(SIGPIPE, SIG_IGN);

    int listen_port = atoi(argv[1]);
    const char* remote_host = argv[2];
    int remote_port = atoi(argv[3]);

    int server_fd;
    struct sockaddr_in server_addr, client_addr;

    server_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (server_fd < 0) {
        perror("socket creation failed");
        exit(1);
    }

    int opt = 1;
    if (setsockopt(server_fd, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt)) < 0) {
        perror("setsockopt failed");
        close(server_fd);
        exit(1);
    }

    memset(&server_addr, 0, sizeof(server_addr));
    server_addr.sin_family = AF_INET;
    server_addr.sin_addr.s_addr = INADDR_ANY;
    server_addr.sin_port = htons(listen_port);

    if (bind(server_fd, (struct sockaddr*)&server_addr, sizeof(server_addr)) < 0) {
        perror("bind failed");
        close(server_fd);
        exit(1);
    }

    if (listen(server_fd, 16) < 0) {
        perror("listen failed");
        close(server_fd);
        exit(1);
    }

    printf("Simple proxy listening on port %d -> %s:%d\n", listen_port, remote_host, remote_port);
    fflush(stdout);

    while (1) {
        socklen_t client_len = sizeof(client_addr);
        int client_fd = accept(server_fd, (struct sockaddr*)&client_addr, &client_len);
        if (client_fd < 0) {
            perror("accept failed");
            continue;
        }

        printf("New connection from %s:%d\n",
               inet_ntoa(client_addr.sin_addr), ntohs(client_addr.sin_port));
        fflush(stdout);

        struct worker_args* wa = malloc(sizeof(struct worker_args));
        if (!wa) {
            perror("malloc worker_args");
            close(client_fd);
            continue;
        }
        wa->client_fd = client_fd;
        wa->remote_host = remote_host;
        wa->remote_port = remote_port;

        pthread_t worker;
        if (pthread_create(&worker, NULL, connection_worker, wa) != 0) {
            perror("pthread_create worker");
            free(wa);
            close(client_fd);
            continue;
        }
        pthread_detach(worker);
    }

    close(server_fd);
    return 0;
}
