# proxy/simple_proxy.py
import socket
import threading
import sys

class SimpleProxy:
    def __init__(self, listen_addr, remote_addr):
        self.listen_addr = listen_addr
        self.remote_addr = remote_addr
        self.server = None
        self.running = False

    def start(self):
        host, port = self.listen_addr.split(':')
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        # Set socket options for proper cleanup
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

        try:
            self.server.bind((host, int(port)))
            self.server.listen(5)
            self.running = True

            while self.running:
                try:
                    client, addr = self.server.accept()
                    # Use daemon threads that exit when main exits
                    relay_thread = threading.Thread(target=self._relay, args=(client,))
                    relay_thread.daemon = True
                    relay_thread.start()
                except socket.error:
                    if self.running:
                        print("Error accepting connection")
                    break
        except Exception as e:
            print(f"Server error: {e}")
        finally:
            self.stop()

    def stop(self):
        self.running = False
        if self.server:
            try:
                self.server.close()
            except:
                pass

    def _relay(self, client_socket):
        remote = None
        try:
            remote_host, remote_port = self.remote_addr.split(':')
            remote = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            remote.connect((remote_host, int(remote_port)))

            # Use daemon threads that exit when main exits
            t1 = threading.Thread(target=self._forward, args=(client_socket, remote))
            t2 = threading.Thread(target=self._forward, args=(remote, client_socket))
            t1.daemon = True
            t2.daemon = True
            t1.start()
            t2.start()

            # Wait for threads to complete
            t1.join()
            t2.join()

        except Exception as e:
            print(f"Relay error: {e}")
        finally:
            # Clean up sockets
            if remote:
                try:
                    remote.close()
                except:
                    pass
            try:
                client_socket.close()
            except:
                pass

    def _forward(self, source, destination):
        try:
            while True:
                try:
                    data = source.recv(4096)
                    if not data:
                        break
                    destination.send(data)
                except socket.error:
                    break
        except Exception:
            pass  # Connection closed
        finally:
            # Close sockets safely
            try:
                source.close()
            except:
                pass
            try:
                destination.close()
            except:
                pass

if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: python simple_proxy.py <listen_addr> <remote_addr>")
        print("Example: python simple_proxy.py 0.0.0.0:15555 10.10.70.10:5555")
        sys.exit(1)

    proxy = SimpleProxy(sys.argv[1], sys.argv[2])
    print(f"Starting simple proxy: {sys.argv[1]} -> {sys.argv[2]}")
    proxy.start()