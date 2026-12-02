"""测试包。

每个测试模块在导入库之前会把工作区根目录加入 ``sys.path``，因此
``python3 -m unittest discover -s tests -v`` 在普通模式与 ``-I``
隔离模式下都能运行，库代码本身不依赖该引导。
"""
