"""One entry point for the macOS standalone installer, hooks and isolated worker."""

import sys

if __name__ == "__main__":
    mode = sys.argv[1:2]
    if mode == ["hook"]:
        from adapters.codex_personal import run_hook

        del sys.argv[1]
        run_hook()
    elif mode == ["worker"]:
        from adapters.codex_sol import run_worker

        del sys.argv[1]
        run_worker()
    else:
        from codex_personal import main

        raise SystemExit(main())
