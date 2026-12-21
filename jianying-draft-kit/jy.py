"""兼容别名：与 jianying.py 完全相同的入口（旧文档里写的是 jy.py）。"""
import sys
sys.dont_write_bytecode=True
from lib.jy_cli import main

if __name__ == '__main__':
    sys.exit(main())
