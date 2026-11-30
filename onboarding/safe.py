import sys
import traceback


def run(main):
    """Runs main, logging an unexpected error without its message."""
    try:
        return main()
    except Exception as error:
        print(f"Failed with {type(error).__name__}", file=sys.stderr)
        for frame in traceback.extract_tb(error.__traceback__):
            print(f"  {frame.filename}:{frame.lineno} in {frame.name}", file=sys.stderr)
        return 1
