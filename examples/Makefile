# Makefile for CC2640 example hardware tests (run from repo; requires target HW).
#
# Usage:
#   make -C examples test-led PORT=/dev/tty.usbmodem1101
#   make -C examples test-epd PORT=/dev/tty.usbmodem1101
#   make -C examples test-epd EXAMPLE=epd29_image PORT=/dev/tty.usbmodem1101

ROOT := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))/..)
PYTHON ?= $(ROOT)/.venv/bin/python
PORT ?= /dev/tty.usbmodem1101
SPEED ?= 5000
FORMAT ?= oscan1
EXAMPLE ?= epd29_white

.PHONY: help test-led test-epd

help:
	@echo "Targets (example HW tests):"
	@echo "  make -C examples test-led  PORT=/dev/tty.usbmodemXXXX   # tests/hw/test_example_led_hw.py"
	@echo "  make -C examples test-epd  PORT=/dev/tty.usbmodemXXXX [EXAMPLE=epd29_white]"
	@echo ""
	@echo "Vars: PORT=$(PORT) SPEED=$(SPEED) FORMAT=$(FORMAT) EXAMPLE=$(EXAMPLE)"

test-led:
	cd $(ROOT) && $(PYTHON) tests/hw/test_example_led_hw.py --port $(PORT) --speed $(SPEED) --format $(FORMAT)

test-epd:
	cd $(ROOT) && $(PYTHON) tests/hw/test_example_epd_hw.py --port $(PORT) --speed $(SPEED) --format $(FORMAT) --example $(EXAMPLE)
