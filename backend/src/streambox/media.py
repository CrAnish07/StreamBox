from functools import partial
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from streambox.core.config import get_settings
from streambox.storage.local import hls_root


class MediaHandler(SimpleHTTPRequestHandler):
    extensions_map = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".m3u8": "application/vnd.apple.mpegurl",
        ".ts": "video/mp2t",
    }

    def end_headers(self) -> None:
        settings = get_settings()
        self.send_header("Access-Control-Allow-Origin", settings.web_origin)
        self.send_header("Access-Control-Allow-Methods", "GET, HEAD, OPTIONS")
        self.send_header("Access-Control-Expose-Headers", "Content-Length")
        if self.path.lower().split("?", maxsplit=1)[0].endswith(".m3u8"):
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate")
        elif self.path.lower().split("?", maxsplit=1)[0].endswith(".ts"):
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        super().end_headers()

    def do_OPTIONS(self) -> None:
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def list_directory(self, path: str) -> None:
        self.send_error(HTTPStatus.NOT_FOUND)
        return None


def main() -> None:
    settings = get_settings()
    root = hls_root(settings.storage_root)
    root.mkdir(parents=True, exist_ok=True)
    handler = partial(MediaHandler, directory=str(root))
    server = ThreadingHTTPServer((settings.media_host, settings.media_port), handler)
    print(f"StreamBox media server listening on {settings.media_host}:{settings.media_port}")
    server.serve_forever()


if __name__ == "__main__":
    main()
