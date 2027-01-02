# Deploying to a device

Use this to try a working tree on real hardware. It is not a release; for that, see `releasing.md`.

```bash
./deploy.sh                              # pistomp@pistomp.local
PISTOMP_HOST=192.168.1.50 ./deploy.sh    # another device; PISTOMP_USER also works
```

`deploy.sh` rsyncs `src/pistomp_recovery/`, uncommitted changes included, over the installed copy in `/opt/pistomp/venvs/pistomp-recovery`, and restarts the service. That stops pi-Stomp and puts recovery on the LCD. It doesn't check that recovery stayed up, so read the logs.

It runs with `--delete`: files edited on the device are lost. The next upgrade of `pistomp-recovery` overwrites a deployed tree. To go back to the packaged files, pick **Reset Packages** in recovery.

## What it does not ship

| Skipped | To test a change to it |
| --- | --- |
| `pyproject.toml`, `uv.lock` | Build and install the `.deb`: see `releasing.md` |
| `debian/` (service unit, `postinst`, Depends) | The same |

## On the device

```bash
sudo systemctl start pistomp-recovery      # recovery takes the LCD
sudo systemctl start mod-ala-pi-stomp      # give it back to pi-Stomp
sudo journalctl -u pistomp-recovery -f     # live logs
ps-record-lcd --still -o /tmp/lcd.png      # screenshot of the LCD; without --still, a video
```

To see the crash screen without a crash, stop the service and run recovery by hand:

```bash
sudo systemctl stop pistomp-recovery
/opt/pistomp/venvs/pistomp-recovery/bin/python -m pistomp_recovery --force-crash --log DEBUG
```

`--force-menu` opens the main menu instead. Choose Exit to return to pi-Stomp.
