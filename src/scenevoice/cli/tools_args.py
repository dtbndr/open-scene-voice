from scenevoice.tools.checks import TOOL_CHECKS
from scenevoice.tools.settings import SETTING_NAMES


def add_tools_parser(subparsers) -> None:
    tools = subparsers.add_parser(
        "tools",
        allow_abbrev=False,
        help="show and set up the local tools you installed",
        description="Shows which local tools are available and stores their settings. "
        "SceneVoice installs and downloads nothing.",
    )
    commands = tools.add_subparsers(dest="tools_command", required=True)
    commands.add_parser(
        "status",
        allow_abbrev=False,
        help="print which tools are present and the saved settings as one JSON line",
        description="Prints one JSON line saying which tools are present and what the settings are. "
        "It runs no tool.",
    )
    check_parser = commands.add_parser(
        "check",
        allow_abbrev=False,
        help="run each tool once and print which are available as one JSON line",
        description="Runs a short test with each tool that is present and prints one JSON line "
        "saying which are available.",
    )
    check_parser.add_argument(
        "--tool",
        choices=[tool.name for tool in TOOL_CHECKS],
        help="check only this tool",
    )
    set_parser = commands.add_parser(
        "set",
        allow_abbrev=False,
        help="save one tool setting",
        description="Saves one setting in the per-user tools file. "
        "SCENEVOICE_LOCAL_TTS_MODEL is a local folder path for --model local-custom; "
        "SCENEVOICE_LOCAL_HTTP_URL, SCENEVOICE_LOCAL_HTTP_ASR_URL, and "
        "SCENEVOICE_LOCAL_HTTP_DESIGN_URL must be loopback http:// URLs; "
        "SCENEVOICE_LOCAL_HTTP_MODEL, SCENEVOICE_LOCAL_HTTP_ASR_MODEL, and "
        "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL are model names.",
    )
    set_parser.add_argument("name", metavar="NAME", choices=SETTING_NAMES, help="one of: " + ", ".join(SETTING_NAMES))
    set_parser.add_argument(
        "value",
        metavar="VALUE",
        help="a local folder path (SCENEVOICE_LOCAL_TTS_MODEL), a loopback http:// URL "
        "(SCENEVOICE_LOCAL_HTTP_URL, SCENEVOICE_LOCAL_HTTP_ASR_URL, SCENEVOICE_LOCAL_HTTP_DESIGN_URL), "
        "or a model name (SCENEVOICE_LOCAL_HTTP_MODEL, SCENEVOICE_LOCAL_HTTP_ASR_MODEL, "
        "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL)",
    )
    remove_parser = commands.add_parser(
        "remove",
        allow_abbrev=False,
        help="remove one tool setting",
        description="Removes one setting from the per-user tools file.",
    )
    remove_parser.add_argument("name", metavar="NAME", choices=SETTING_NAMES, help="one of: " + ", ".join(SETTING_NAMES))
