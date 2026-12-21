/* SPDX-License-Identifier: GPL-2.0-only WITH Linux-syscall-note */
// checkm8_usbh - ioctl interface of /dev/checkm8, gaster.c has a copy
// Copyright (c) 2026 The PureDarwin Project
#ifndef CHECKM8_USB_H
#define CHECKM8_USB_H

#include <linux/types.h>
#include <linux/ioctl.h>

#define CHECKM8_IOC_MAGIC 'K'

#define CHECKM8_MAX_DATA 0x1000

struct checkm8_ctrl {
	__u8  bRequestType;
	__u8  bRequest;
	__u16 wValue;
	__u16 wIndex;
	__u16 wLength;
	__u32 timeout_ms;
	__s32 result;
	__s32 status;
	__u32 actual_length;
	__u8  data[CHECKM8_MAX_DATA];
};

struct checkm8_abort_ctrl {
	__u8  bRequestType;
	__u8  bRequest;
	__u16 wValue;
	__u16 wIndex;
	__u16 wLength;
	__u32 abort_delay_ns;
	__s32 result;
	__s32 status;
	__u32 actual_length;
	__u8  data[CHECKM8_MAX_DATA];
};

struct checkm8_serial {
	char serial[256];
	__u16 cpid;
};

#define CHECKM8_FIND_DEVICE  _IOR(CHECKM8_IOC_MAGIC, 0, struct checkm8_serial)
#define CHECKM8_CTRL_XFER    _IOWR(CHECKM8_IOC_MAGIC, 1, struct checkm8_ctrl)
#define CHECKM8_CTRL_ABORT   _IOWR(CHECKM8_IOC_MAGIC, 2, struct checkm8_abort_ctrl)
#define CHECKM8_USB_RESET    _IO(CHECKM8_IOC_MAGIC, 3)
#define CHECKM8_RELEASE      _IO(CHECKM8_IOC_MAGIC, 4)

#endif
