# WAX206 OpenWrt 256M GitHub Actions

This project builds OpenWrt 25.12.5 for Netgear WAX206 from the official OpenWrt source and patches only the WAX206 NAND layout.

## Target

- SoC: MediaTek MT7622
- Device: Netgear WAX206
- NAND: 256 MiB
- Kernel partition inside `firmware`: 6 MiB
- Expanded `firmware`: 178 MiB (`0x0b200000`)
- UBI partition: 172 MiB (`0x0ac00000`)
- LuCI web interface + Chinese language pack only

The expanded layout intentionally removes the original top-level partitions that would overlap the expanded `firmware` range. The NAND tail remains unpartitioned.

## Build

Push the repository to GitHub and run:

`Actions -> Build WAX206 OpenWrt 256M -> Run workflow`

The workflow downloads OpenWrt `v25.12.5` directly from `git.openwrt.org`, updates feeds, patches the WAX206 DTS and image recipe, builds, verifies the compiled DTB, and uploads the firmware artifacts.

## Flash sequence

1. Use the generated `*-recovery.itb` with NMRPflash to boot/flash the recovery image, using the same Ethernet/NMRP workflow you have already verified on the WAX206.
2. After recovery boots, SSH to `root@192.168.1.1` and run `cat /proc/mtd`. The important point is that `firmware` must be around `0xb200000`, with 6 MiB kernel and a large UBI partition.
3. Copy the generated `*sysupgrade.bin` to `/tmp` and run:

   `sysupgrade -n /tmp/<your-wax206-sysupgrade.bin>`

4. After reboot, check:

   `df -h`

Expected result is approximately 26-27 MiB `/rom` and around 143 MiB `/overlay`, depending on the exact OpenWrt build contents and UBI overhead.

Do not run the normal sysupgrade from the old 17 MiB persistent OpenWrt before booting the expanded recovery image, because the partition table itself is being changed.
