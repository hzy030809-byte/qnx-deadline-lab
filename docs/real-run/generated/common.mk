# common.mk - QNX recursive-make project settings (SDP 8.0).
# Place at project root; variant dirs: nto/x86_64/o.le etc.
ifndef QCONFIG
QCONFIG=qconfig.mk
endif
include $(QCONFIG)

NAME=deadline_probe
SRCS=deadline_probe.c
CCFLAGS += -O2 -Wall -Wextra -D_QNX_SOURCE
LDFLAGS += -lm

include $(MKFILES_ROOT)/qtargets.mk
