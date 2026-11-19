"""Create a one-time pairing code for a new phone:

    docker compose exec ttm python -m ttm.pairing            # code for the account that owns this server's data
    docker compose exec ttm python -m ttm.pairing --label "Marc's Pixel"

Enter the code in the app (valid 10 minutes, single use). Also: --list, --revoke <device id>, --revoke-all.
"""
import argparse

from . import sessions


def main():
    ap = argparse.ArgumentParser(prog="ttm.pairing", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--uid", help="account to pair into (default: the account that owns this server's data)")
    ap.add_argument("--label", default="", help="note shown next to the code")
    ap.add_argument("--ttl", type=int, default=sessions.CODE_TTL, help="seconds the code stays valid")
    ap.add_argument("--list", action="store_true", help="list paired devices")
    ap.add_argument("--revoke", metavar="DEVICE_ID")
    ap.add_argument("--revoke-all", action="store_true")
    a = ap.parse_args()
    uid = a.uid or sessions.default_uid()
    if a.list:
        for d in sessions.list_devices(uid):
            print(f"{d['id']}  {d['name']:<24} last seen {d['last_seen']}{'  REVOKED' if d['revoked'] else ''}")
    elif a.revoke:
        print("revoked" if sessions.revoke(uid, a.revoke) else "no such active device")
    elif a.revoke_all:
        print(f"revoked {sessions.revoke_all(uid)} device(s)")
    else:
        code, uid = sessions.create_pair_code(uid, a.label, a.ttl)
        print(f"\n  Pairing code:  {code}\n  Valid for {a.ttl // 60} min, single use. Account: {uid[:8]}...\n")


if __name__ == "__main__":
    main()
