from __future__ import annotations

import argparse


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rpg-table")
    sub = parser.add_subparsers(dest="cmd", required=True)
    serve = sub.add_parser("serve", help="servir l'API REST et le MCP HTTP")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    sub.add_parser("mcp", help="servir les outils MCP en stdio")
    args = parser.parse_args(argv)

    from rpg_table.logging_utils import configure_logging
    configure_logging()

    if args.cmd == "serve":
        import uvicorn
        from rpg_table.api.app import create_app
        from rpg_table.logging_utils import LOG_CONFIG
        uvicorn.run(create_app(), host=args.host, port=args.port, workers=1, ws_max_size=65536, access_log=False,
                    log_config=LOG_CONFIG)
    elif args.cmd == "mcp":
        from rpg_table.mcp.server import create_mcp
        create_mcp(transport="stdio").run("stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
