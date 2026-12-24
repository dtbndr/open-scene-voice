def add_mcp_parser(subparsers) -> None:
    mcp = subparsers.add_parser(
        "mcp",
        allow_abbrev=False,
        help="start the local MCP server over stdio",
        description=(
            "Starts SceneVoice's local MCP server over standard input and output for MCP clients on this computer. "
            "Uses --workspace, SCENEVOICE_WORKSPACE, or the default SceneVoice workspace folder."
        ),
    )
    mcp.add_argument(
        "--workspace",
        default=None,
        metavar="DIR",
        help="absolute path to the workspace folder (overrides SCENEVOICE_WORKSPACE)",
    )
