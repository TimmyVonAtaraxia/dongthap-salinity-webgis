"""Serve an isolated loopback snapshot preview; never restart the shared service or load .env."""
import argparse
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8027)
    parser.add_argument('--build', type=Path, default=ROOT / 'outputs/integration_delivery_20261204/web')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or args.port in (8000, 8016):
        parser.error('Use a separate local preview port, not 8000 or 8016.')
    build = args.build.resolve()
    if not build.is_relative_to(ROOT / 'outputs/integration_delivery_20261204') or not (build / 'workspace.html').exists():
        parser.error('Build the isolated frontend inside outputs/integration_delivery_20261204 first.')
    os.environ['WEBGIS_RESEARCH_MODE'] = 'snapshot'
    os.environ['WEBGIS_DSS_WRITES_ENABLED'] = 'false'
    os.environ['WEBGIS_SECURITY_ENABLED'] = 'true'
    from backend.main import app
    from fastapi.staticfiles import StaticFiles
    from fastapi.responses import RedirectResponse
    import uvicorn

    @app.get('/api/v1/delivery-version')
    def version():
        import hashlib
        return dict(mode='ISOLATED_LOCAL_PREVIEW', frontend_sha256=hashlib.sha256((build / 'workspace.html').read_bytes()).hexdigest(),
                    root=str(ROOT), build=str(build), database_writes_enabled=False)

    @app.get('/')
    def start():
        return RedirectResponse('/workspace.html')

    app.mount('/', StaticFiles(directory=build, html=True), name='delivery-preview')
    uvicorn.run(app, host='127.0.0.1', port=args.port)


if __name__ == '__main__':
    main()
