import logging
import os
import sys
from pathlib import Path

from scenevoice.keys import key_file_path as default_key_file_path
from scenevoice.synth import ProviderFactory, run_synth


def run_synth_command(args, provider_factory: ProviderFactory) -> int:
    # python-dotenv warns on malformed lines (possibly echoing .env content) to
    # stderr; every stderr line must be a `scenevoice synth:` line instead.
    logging.getLogger("dotenv.main").disabled = True
    return run_synth(
        plan_path=args.plan,
        stdin=sys.stdin,
        process_env=os.environ,
        dotenv_path=Path(".env"),
        out_dir=args.out,
        voice=args.voice,
        model=args.model,
        instruction=args.instruction,
        scene=args.scene,
        provider_factory=provider_factory,
        stderr=sys.stderr,
        key_file_path=default_key_file_path(os.environ),
        progress_mode=args.progress,
        strict_markup=args.strict_markup,
        dry_run=args.dry_run,
        stdout=sys.stdout,
    )
