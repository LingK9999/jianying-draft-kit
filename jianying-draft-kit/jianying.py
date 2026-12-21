"""jianying-draft-kit 命令行入口：python jianying.py <view|inspect|find|ops|preview|frame|resources|info|api|clone> ..."""
import sys
sys.dont_write_bytecode=True
from lib.jy_cli import main

if __name__ == '__main__':
    sys.exit(main())
