#!/usr/bin/env python3
"""Encrypt files for the passphrase-locked pages on almostarealboy.com. Uses only the public key in backlog/config.json,
so nothing here can open what it seals. Same envelope as the backlog page (ECDH P-256, HKDF, AES-256-GCM)."""
import base64, json, os, struct, sys
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
ALG, INFO = "ECDH-P256+HKDF-SHA256+AES-256-GCM", b"aarb-backlog-v1"
b64 = lambda b: base64.b64encode(b).decode()
u = lambda n: base64.urlsafe_b64encode(n.to_bytes(32, "big")).rstrip(b"=").decode()
i = lambda s: int.from_bytes(base64.urlsafe_b64decode(s + "=" * (-len(s) % 4)), "big")

def seal(config, plain):
    k = config["public_key_jwk"]; pub = ec.EllipticCurvePublicNumbers(i(k["x"]), i(k["y"]), ec.SECP256R1()).public_key()
    e = ec.generate_private_key(ec.SECP256R1()); n = e.public_key().public_numbers(); salt, iv = os.urandom(16), os.urandom(12)
    key = HKDF(SHA256(), 32, salt, INFO).derive(e.exchange(ec.ECDH(), pub))
    return {"version": 1, "alg": ALG, "ephemeral_public_jwk": {"kty": "EC", "crv": "P-256", "x": u(n.x), "y": u(n.y)}, "hkdf_salt": b64(salt), "iv": b64(iv)}, AESGCM(key).encrypt(iv, plain, None)

def seal_json(config, plain): h, c = seal(config, plain); return json.dumps({**h, "ciphertext": b64(c)})
def seal_bin(config, plain): h, c = seal(config, plain); h = json.dumps(h).encode(); return b"AAR1" + struct.pack(">I", len(h)) + h + c

def job_private(secret):
    """The upload job's own key pair, made from the Upload-Post key. The studio locks a request to its public half."""
    d = int.from_bytes(HKDF(SHA256(), 48, None, b"aarb-studio-job-v1").derive(secret.encode()), "big")
    return ec.derive_private_key(d % (0xffffffff00000000ffffffffffffffffbce6faada7179e84f3b9cac2fc632551-1) + 1, ec.SECP256R1())
def job_public(secret): n = job_private(secret).public_key().public_numbers(); return {"kty": "EC", "crv": "P-256", "x": u(n.x), "y": u(n.y)}
def job_open(secret, b):
    """b = 65-byte public point, 16-byte salt, 12-byte iv, then the locked text"""
    p = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b[:65]); k = HKDF(SHA256(), 32, b[65:81], b"aarb-studio-request-v1").derive(job_private(secret).exchange(ec.ECDH(), p))
    return AESGCM(k).decrypt(b[81:93], b[93:], None)

def state(secret, data, back=False):
    """The job's own memory between runs, locked with a key made from the Upload-Post key."""
    a = AESGCM(HKDF(SHA256(), 32, None, b"aarb-studio-state-v1").derive(secret.encode()))
    if back: return a.decrypt(data[:12], data[12:], None)
    iv = os.urandom(12); return iv + a.encrypt(iv, data, None)

if __name__ == "__main__":  # seal.py open|save WORKDIR OUTDIR CONFIG
    mode, work, out, cfg = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]), json.loads(Path(sys.argv[4]).read_text())
    key = os.environ["UPLOAD_POST_API_KEY"]; f = out/"state.bin"
    if mode == "open":
        try: (work/"old.json").write_bytes(state(key, f.read_bytes(), True))
        except Exception: print("No earlier numbers to continue from.")
        try: (work/"uploads.json").write_bytes(state(key, (out/"uploads.bin").read_bytes(), True))
        except Exception: pass
    else:
        d = json.dumps({**json.loads((work/"data.json").read_text(encoding="utf-8")), "jobKey": job_public(key)}, ensure_ascii=False).encode(); out.mkdir(parents=True, exist_ok=True)
        (out/"data.json").write_text(seal_json(cfg, d)); f.write_bytes(state(key, d))
