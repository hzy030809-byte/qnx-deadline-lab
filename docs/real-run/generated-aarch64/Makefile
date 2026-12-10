# QNX Deadline Lab - build for QNX 8.0 with SDP 8.0.
# Source the SDP environment first:  . $QNX_SDP/qnxsdp-env.sh
# (path depends on your QNX Software Center install, e.g. ~/qnx800)

TARGET ?= aarch64le
QCC = qcc -Vgcc_nto$(TARGET)
CFLAGS = -O2 -Wall -Wextra -D_QNX_SOURCE

all: deadline_probe

deadline_probe: deadline_probe.c
	$(QCC) $(CFLAGS) -o $@ $<

# aarch64le (Raspberry Pi 5 / most SoCs) and x86_64 (QEMU) variants:
aarch64le:
	$(MAKE) TARGET=aarch64le

x86_64:
	$(MAKE) TARGET=x86_64

clean:
	rm -f deadline_probe

.PHONY: all aarch64le x86_64 clean
