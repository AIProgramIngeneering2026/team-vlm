"""Read-only external stamp download. Provider URL is operator configuration."""
import io
import os
import queue
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.request import build_opener, HTTPRedirectHandler
from PIL import Image as PILImage, UnidentifiedImageError
from .contracts import Image, ToolResult
from .errors import InvalidParams, ToolExecutionError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


class StampAdapter:
    def __init__(self, url, attempt_timeout=1.0, total_timeout=2.0, attempts=2):
        if attempt_timeout <= 0 or total_timeout <= 0 or not 1 <= attempts <= 3:
            raise ValueError('Invalid timeout/retry policy')
        self.url = url
        self.attempt_timeout, self.total_timeout, self.attempts = attempt_timeout, total_timeout, attempts

    def _request(self, timeout):
        try:
            response = build_opener(NoRedirect()).open(self.url, timeout=timeout)
        except HTTPError as error:
            response = error
        with response:
            return response.status, response.headers, response.read(262145)

    def fetch(self):
        status, headers, body = self._request(self.attempt_timeout)
        if status != 200 or headers.get_content_type() != 'image/png':
            raise ToolExecutionError('external_contract', 'Expected HTTP 200 image/png')
        return self.decode(body)

    @staticmethod
    def decode(body):
        try:
            with PILImage.open(io.BytesIO(body)) as image:
                if len(body) > 262144 or image.format != 'PNG' or image.size != (16, 16):
                    raise ValueError('Expected 16x16 PNG')
                image.load()
                return image.convert('RGB')
        except (ValueError, OSError, UnidentifiedImageError):
            raise ToolExecutionError('external_content', 'Expected a readable 16x16 PNG stamp') from None


class StampTool:
    name = 'stamp'

    def __init__(self, adapter=None):
        self.adapter = adapter or StampAdapter(os.environ.get('POSTCARD_STAMP_URL', 'http://127.0.0.1:8090/stamp.png'))

    def validate(self, params):
        if params:
            raise InvalidParams('params', 'stamp accepts an empty object')

    def run(self, image, params, ctx):
        stamp = self.adapter.fetch()
        pixels = image.pixels()
        pixels.paste(stamp, (max(0, pixels.width - 16), 0))
        return ToolResult.ok(Image(pixels))
