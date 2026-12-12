"""Mechanical byte-for-byte export of the client live engine, with explicit JVM boundaries."""
import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "live-probe/src/main/java"
PACKAGE = Path("com/fongmi/android/tv/model/broadcast")
SHARED = ("RoomProvider", "PlatformSupport", "PureSupport", "DirectRoomProvider",
          "LiveProviders", "BroadcastHttp", "HuyaToken", "DouyinSignature", "LiveMediaLease", "LiveRuleProvider", "LiveOutput")


def fingerprint(files):
    return hashlib.sha256(json.dumps(files, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def verify(client=None):
    manifest = json.loads((ROOT / "live-probe/adapter-sources.json").read_text())
    for name, digest in manifest["files"].items():
        if hashlib.sha256((DEST / name).read_bytes()).hexdigest() != digest:
            raise ValueError("EXPORTED_ADAPTER_CHANGED: " + name)
        if client:
            if hashlib.sha256((Path(client) / manifest["origins"][name]).read_bytes()).hexdigest() != digest:
                raise ValueError("CLIENT_ADAPTER_CHANGED: " + name)
    if manifest["adapterVersion"] != fingerprint(manifest["files"]):
        raise ValueError("ADAPTER_FINGERPRINT_MISMATCH")
    if manifest["providerCount"] != 34:
        raise ValueError("NATIVE_COVERAGE_MISMATCH")
    return manifest


def export(client):
    client = Path(client)
    source = client / "app/src/main/java" / PACKAGE
    providers = re.findall(r"new (\w+Provider)\(", (source / "LiveProviders.java").read_text())
    if len(providers) != 34 or len(set(providers)) != 34:
        raise ValueError("NATIVE_COVERAGE_MISMATCH")
    origins = {str(PACKAGE / (name + ".java")).replace("\\", "/"):
               "app/src/main/java/" + str(PACKAGE / (name + ".java")).replace("\\", "/")
               for name in [*providers, *SHARED]}
    origins["com/github/catvod/utils/CallTimeout.java"] = "catvod/src/main/java/com/github/catvod/utils/CallTimeout.java"
    files = {}
    for name, origin in origins.items():
        data = (client / origin).read_bytes()
        target = DEST / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        files[name] = hashlib.sha256(data).hexdigest()
    document = dict(providerCount=34, adapterVersion=fingerprint(files), files=files, origins=origins)
    (ROOT / "live-probe/adapter-sources.json").write_text(json.dumps(document, indent=2) + "\n")
    verify(client)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--client")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    if args.verify:
        print(verify(args.client)["adapterVersion"])
    elif args.client:
        export(args.client)
    else:
        parser.error("--client required for export")
