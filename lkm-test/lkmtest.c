// SPDX-License-Identifier: GPL-2.0
/*
 * lkmtest - a minimal loadable kernel module used to prove that a
 * de-protected (UH/RKP/KDP off) Samsung Exynos s5e8845 kernel accepts an
 * unsigned, out-of-tree module at runtime.
 *
 * Built by the lkm-test.yml workflow as a Kleaf ddk_module against the exact
 * s5e8845_user kernel of the same run, so its vermagic matches. Flash that
 * kernel, then on the device:
 *
 *     insmod /data/local/tmp/lkmtest.ko
 *     dmesg | grep lkmtest        # -> "lkmtest: loaded ..."
 *     rmmod lkmtest
 *
 * If that works, runtime kernel-module loading is open on this device and the
 * same door is what KernelSU-Next's LKM mode would walk through.
 */
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/module.h>

static int __init lkmtest_init(void)
{
	pr_info("lkmtest: loaded - out-of-tree LKM running on de-protected s5e8845\n");
	return 0;
}

static void __exit lkmtest_exit(void)
{
	pr_info("lkmtest: unloaded\n");
}

module_init(lkmtest_init);
module_exit(lkmtest_exit);

MODULE_LICENSE("GPL");
MODULE_AUTHOR("der-meddler");
MODULE_DESCRIPTION("Minimal LKM: proves runtime module loading on a de-protected Samsung Exynos kernel");
