# 本地合成演示：全部目标仅限 127.0.0.1，无需联网、无需安装第三方依赖。

PYTHON ?= python3
STATIC_PORT ?= 8000
RESOLVER_PORT ?= 8061

.PHONY: help build serve stop verify clean check

help:
	@echo "make build   生成两站点公开目录与内部定位资料（合成数据）"
	@echo "make serve   后台启动静态服务(:$(STATIC_PORT)) 与内部解析服务(:$(RESOLVER_PORT))"
	@echo "make verify  对运行中的服务执行全部核验（真实 HTTP + node 运行 + 边界条件）"
	@echo "make check   build + serve + verify 一条龙（等价 ./run_all.sh 的服务驻留版）"
	@echo "make stop    停止后台服务"
	@echo "make clean   删除 generated/"

build:
	$(PYTHON) -I build/build.py

serve: build
	@mkdir -p generated/run generated/reports
	$(PYTHON) -I tools/static_server.py --port $(STATIC_PORT) \
	  >generated/reports/static_server.out.log 2>&1 & echo $$! > generated/run/static.pid
	$(PYTHON) -I tools/resolver_server.py --port $(RESOLVER_PORT) \
	  >generated/reports/resolver_server.out.log 2>&1 & echo $$! > generated/run/resolver.pid
	@echo "静态服务:   http://127.0.0.1:$(STATIC_PORT)/"
	@echo "解析服务:   http://127.0.0.1:$(RESOLVER_PORT)/healthz （仅回环）"
	@echo "停止服务:   make stop"

verify:
	$(PYTHON) -I tools/verify.py \
	  --static-base http://127.0.0.1:$(STATIC_PORT) \
	  --resolver-base http://127.0.0.1:$(RESOLVER_PORT)

check: build
	@./run_all.sh

stop:
	@test -f generated/run/static.pid && kill "$$(cat generated/run/static.pid)" 2>/dev/null || true
	@test -f generated/run/resolver.pid && kill "$$(cat generated/run/resolver.pid)" 2>/dev/null || true
	@rm -rf generated/run
	@echo "已停止后台服务。"

clean:
	rm -rf generated/
