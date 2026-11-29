import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from zlang.cli import main

if __name__ == "__main__":
    sys.exit(main())
