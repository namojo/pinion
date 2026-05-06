"""Function that tries to use the network; should be blocked by the sandbox."""


def fetch(url: str = "http://example.com") -> str:
    import socket

    s = socket.socket()
    s.connect(("example.com", 80))
    return "should not reach here"
