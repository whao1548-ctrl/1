"""Start the web application or the transitional camera prototype."""
import sys


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--legacy":
        sys.argv.pop(1)
        from legacy_coach import main as run_legacy
        run_legacy()
    else:
        from web_app import main as run_web
        run_web()


if __name__ == "__main__":
    main()
