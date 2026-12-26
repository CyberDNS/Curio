from fastapi.staticfiles import StaticFiles


class MediaFiles(StaticFiles):
    """Static media whose files came from third parties.

    Older versions stored SVG files, which a browser runs as a document when
    opened directly. This policy keeps any such file from running script or
    loading anything on Curio's origin; <img> display is unaffected.
    """

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response
