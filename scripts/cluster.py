#!/usr/bin/env python3
"""Public submit3 entry point. Connection details stay in the user's SSH config."""
import sys

sys.dont_write_bytecode = True
from transport import Node, main

if __name__ == "__main__":
    sys.exit(main({"submit3": Node("submit3")}, default="submit3"))
