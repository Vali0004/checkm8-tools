// SPDX-License-Identifier: GPL-2.0-only
// checkm8_usb - cancel USB control transfers from the kernel, without a syscall round trip
// Copyright (c) 2026 The PureDarwin Project
//
// the delay only says when the unlink is requested, so callers should steer by actual_length

#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/usb.h>
#include <linux/miscdevice.h>
#include <linux/fs.h>
#include <linux/uaccess.h>
#include <linux/completion.h>
#include <linux/slab.h>
#include <linux/delay.h>
#include <linux/mutex.h>
#include <linux/err.h>
#include <linux/string.h>

#include "checkm8_usbh.h"

#define APPLE_VID   0x05AC
#define DFU_PID     0x1227

#define CHECKM8_MAX_TIMEOUT_MS		5000U
#define CHECKM8_MAX_ABORT_DELAY_NS	(60 * NSEC_PER_MSEC)
/* Longest busy-wait with preemption disabled */
#define CHECKM8_MAX_SPIN_NS		(500 * NSEC_PER_USEC)

MODULE_LICENSE("GPL");
MODULE_AUTHOR("PureDarwin");
MODULE_DESCRIPTION("Precise USB control transfer abort for checkm8");

static DEFINE_MUTEX(dev_lock);
static struct usb_device *dfu_udev;

struct urb_context {
	struct completion done;
	int status;
	int actual_length;
};

static void urb_complete(struct urb *urb)
{
	struct urb_context *ctx = urb->context;

	ctx->status = urb->status;
	ctx->actual_length = urb->actual_length;
	complete(&ctx->done);
}

static int do_ctrl_xfer(struct checkm8_ctrl __user *user_ctrl)
{
	struct checkm8_ctrl *ctrl;
	void *data = NULL;
	unsigned int pipe;
	bool in;
	int ret;

	/* The struct carries a 4 KiB buffer: too big for the kernel stack. */
	ctrl = memdup_user(user_ctrl, sizeof(*ctrl));
	if (IS_ERR(ctrl))
		return PTR_ERR(ctrl);

	if (ctrl->wLength > CHECKM8_MAX_DATA) {
		ret = -EINVAL;
		goto out_free;
	}

	in = ctrl->bRequestType & USB_DIR_IN;
	if (ctrl->wLength) {
		data = kzalloc(ctrl->wLength, GFP_KERNEL);
		if (!data) {
			ret = -ENOMEM;
			goto out_free;
		}
		if (!in)
			memcpy(data, ctrl->data, ctrl->wLength);
	}

	mutex_lock(&dev_lock);
	if (!dfu_udev) {
		mutex_unlock(&dev_lock);
		ret = -ENODEV;
		goto out_free;
	}
	pipe = in ? usb_rcvctrlpipe(dfu_udev, 0) : usb_sndctrlpipe(dfu_udev, 0);
	ret = usb_control_msg(dfu_udev, pipe, ctrl->bRequest,
			      ctrl->bRequestType, ctrl->wValue, ctrl->wIndex,
			      data, ctrl->wLength,
			      clamp(ctrl->timeout_ms, 1U, CHECKM8_MAX_TIMEOUT_MS));
	mutex_unlock(&dev_lock);

	ctrl->result = min(ret, 0);
	ctrl->status = min(ret, 0);
	ctrl->actual_length = max(ret, 0);
	if (in && ret > 0)
		memcpy(ctrl->data, data, min_t(u32, ret, ctrl->wLength));

	ret = copy_to_user(user_ctrl, ctrl, sizeof(*ctrl)) ? -EFAULT : 0;
out_free:
	kfree(data);
	kfree(ctrl);
	return ret;
}

static int do_ctrl_abort(struct checkm8_abort_ctrl __user *user_ctrl)
{
	struct checkm8_abort_ctrl *ctrl;
	struct usb_ctrlrequest *setup = NULL;
	struct urb_context ctx;
	struct urb *urb = NULL;
	unsigned int pipe;
	void *buf = NULL;
	bool in;
	int ret;

	ctrl = memdup_user(user_ctrl, sizeof(*ctrl));
	if (IS_ERR(ctrl))
		return PTR_ERR(ctrl);

	if (ctrl->wLength > CHECKM8_MAX_DATA ||
	    ctrl->abort_delay_ns > CHECKM8_MAX_ABORT_DELAY_NS) {
		ret = -EINVAL;
		goto out_free;
	}

	urb = usb_alloc_urb(0, GFP_KERNEL);
	setup = kmalloc(sizeof(*setup), GFP_KERNEL);
	buf = kzalloc(max_t(size_t, ctrl->wLength, 1), GFP_KERNEL);
	if (!urb || !setup || !buf) {
		ret = -ENOMEM;
		goto out_free;
	}

	in = ctrl->bRequestType & USB_DIR_IN;
	setup->bRequestType = ctrl->bRequestType;
	setup->bRequest = ctrl->bRequest;
	setup->wValue = cpu_to_le16(ctrl->wValue);
	setup->wIndex = cpu_to_le16(ctrl->wIndex);
	setup->wLength = cpu_to_le16(ctrl->wLength);
	if (!in)
		memcpy(buf, ctrl->data, ctrl->wLength);

	init_completion(&ctx.done);
	ctx.status = -EINPROGRESS;
	ctx.actual_length = 0;

	mutex_lock(&dev_lock);
	if (!dfu_udev) {
		mutex_unlock(&dev_lock);
		ret = -ENODEV;
		goto out_free;
	}
	pipe = in ? usb_rcvctrlpipe(dfu_udev, 0) : usb_sndctrlpipe(dfu_udev, 0);
	usb_fill_control_urb(urb, dfu_udev, pipe, (unsigned char *)setup, buf,
			     ctrl->wLength, urb_complete, &ctx);

	if (ctrl->abort_delay_ns <= CHECKM8_MAX_SPIN_NS) {
		/* Short delays: stay on this CPU so the unlink is not late. */
		preempt_disable();
		ret = usb_submit_urb(urb, GFP_ATOMIC);
		if (!ret) {
			ndelay(ctrl->abort_delay_ns);
			usb_unlink_urb(urb);
		}
		preempt_enable();
	} else {
		ret = usb_submit_urb(urb, GFP_KERNEL);
		if (!ret) {
			unsigned long us = ctrl->abort_delay_ns / NSEC_PER_USEC;

			usleep_range(us, us + 10);
			usb_unlink_urb(urb);
		}
	}

	/* usb_kill_urb() returns only once urb_complete() has run. */
	if (!ret && !wait_for_completion_timeout(&ctx.done,
						 msecs_to_jiffies(1000))) {
		dev_warn(&dfu_udev->dev, "checkm8: unlink timed out\n");
		usb_kill_urb(urb);
	}
	mutex_unlock(&dev_lock);

	ctrl->result = ret;
	ctrl->status = ret ? ret : ctx.status;
	ctrl->actual_length = ret ? 0 : ctx.actual_length;
	if (in && ctrl->actual_length)
		memcpy(ctrl->data, buf,
		       min_t(u32, ctrl->actual_length, ctrl->wLength));
	pr_debug("checkm8: abort delay=%u status=%d actual=%u\n",
		 ctrl->abort_delay_ns, ctrl->status, ctrl->actual_length);

	ret = copy_to_user(user_ctrl, ctrl, sizeof(*ctrl)) ? -EFAULT : 0;
out_free:
	kfree(buf);
	kfree(setup);
	usb_free_urb(urb);
	kfree(ctrl);
	return ret;
}

static int do_usb_reset(void)
{
	struct usb_device *udev;
	int ret;

	mutex_lock(&dev_lock);
	udev = usb_get_dev(dfu_udev);
	mutex_unlock(&dev_lock);
	if (!udev)
		return -ENODEV;

	/*
	 * usb_reset_device() needs the device lock. Take it without dev_lock:
	 * probe and disconnect run under the device lock and take dev_lock.
	 */
	ret = usb_lock_device_for_reset(udev, NULL);
	if (!ret) {
		ret = usb_reset_device(udev);
		usb_unlock_device(udev);
	}
	pr_debug("checkm8: usb_reset_device: %d\n", ret);
	usb_put_dev(udev);
	return ret;
}

static int do_release(void)
{
	mutex_lock(&dev_lock);
	if (dfu_udev) {
		usb_put_dev(dfu_udev);
		dfu_udev = NULL;
	}
	mutex_unlock(&dev_lock);
	return 0;
}

/* Report the bound device, using the serial cached by the USB core so that
 * polling does not add control transfers in the middle of the exploit.
 */
static int do_find_device(struct checkm8_serial __user *user_ser)
{
	struct checkm8_serial ser = {};
	const char *p;

	mutex_lock(&dev_lock);
	if (!dfu_udev) {
		mutex_unlock(&dev_lock);
		return -ENODEV;
	}
	if (dfu_udev->serial)
		strscpy(ser.serial, dfu_udev->serial, sizeof(ser.serial));
	mutex_unlock(&dev_lock);

	p = strstr(ser.serial, "CPID:");
	if (p)
		ser.cpid = (u16)simple_strtoul(p + 5, NULL, 16);

	return copy_to_user(user_ser, &ser, sizeof(ser)) ? -EFAULT : 0;
}

static long checkm8_ioctl(struct file *file, unsigned int cmd, unsigned long arg)
{
	switch (cmd) {
	case CHECKM8_FIND_DEVICE:
		return do_find_device((struct checkm8_serial __user *)arg);
	case CHECKM8_CTRL_XFER:
		return do_ctrl_xfer((struct checkm8_ctrl __user *)arg);
	case CHECKM8_CTRL_ABORT:
		return do_ctrl_abort((struct checkm8_abort_ctrl __user *)arg);
	case CHECKM8_USB_RESET:
		return do_usb_reset();
	case CHECKM8_RELEASE:
		return do_release();
	default:
		return -ENOTTY;
	}
}

static int checkm8_open(struct inode *inode, struct file *file)
{
	return 0;
}

static int checkm8_frelease(struct inode *inode, struct file *file)
{
	return 0;
}

static const struct file_operations checkm8_fops = {
	.owner          = THIS_MODULE,
	.open           = checkm8_open,
	.release        = checkm8_frelease,
	.unlocked_ioctl = checkm8_ioctl,
};

static struct miscdevice checkm8_misc = {
	.minor = MISC_DYNAMIC_MINOR,
	.name  = "checkm8",
	.fops  = &checkm8_fops,
};

static int checkm8_usb_probe(struct usb_interface *intf,
			      const struct usb_device_id *id)
{
	struct usb_device *udev = interface_to_usbdev(intf);

	pr_info("checkm8: DFU device connected: %s\n",
		udev->serial ? udev->serial : "(no serial)");

	mutex_lock(&dev_lock);
	if (dfu_udev)
		usb_put_dev(dfu_udev);
	dfu_udev = usb_get_dev(udev);
	mutex_unlock(&dev_lock);

	return 0;
}

static void checkm8_usb_disconnect(struct usb_interface *intf)
{
	struct usb_device *udev = interface_to_usbdev(intf);

	mutex_lock(&dev_lock);
	if (dfu_udev == udev) {
		usb_put_dev(dfu_udev);
		dfu_udev = NULL;
		pr_info("checkm8: DFU device disconnected\n");
	}
	mutex_unlock(&dev_lock);
}

static int checkm8_usb_pre_reset(struct usb_interface *intf)
{
	return 0;
}

static int checkm8_usb_post_reset(struct usb_interface *intf)
{
	return 0;
}

static const struct usb_device_id checkm8_usb_ids[] = {
	{ USB_DEVICE(APPLE_VID, DFU_PID) },
	{ }
};
MODULE_DEVICE_TABLE(usb, checkm8_usb_ids);

static struct usb_driver checkm8_usb_driver = {
	.name        = "checkm8",
	.probe       = checkm8_usb_probe,
	.disconnect  = checkm8_usb_disconnect,
	.pre_reset   = checkm8_usb_pre_reset,
	.post_reset  = checkm8_usb_post_reset,
	.id_table    = checkm8_usb_ids,
};

static int __init checkm8_init(void)
{
	int ret;

	ret = usb_register(&checkm8_usb_driver);
	if (ret) {
		pr_err("checkm8: usb_register failed: %d\n", ret);
		return ret;
	}

	ret = misc_register(&checkm8_misc);
	if (ret) {
		pr_err("checkm8: misc_register failed: %d\n", ret);
		usb_deregister(&checkm8_usb_driver);
		return ret;
	}

	pr_info("checkm8: loaded, /dev/checkm8 available\n");
	return 0;
}

static void __exit checkm8_exit(void)
{
	do_release();
	misc_deregister(&checkm8_misc);
	usb_deregister(&checkm8_usb_driver);
	pr_info("checkm8: unloaded\n");
}

module_init(checkm8_init);
module_exit(checkm8_exit);
