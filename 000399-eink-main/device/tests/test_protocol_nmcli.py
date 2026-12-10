import unittest

from einkd.network.base import WifiError, normalize_security
from einkd.network.nmcli import build_keyfile, classify_nm_error, parse_scan, split_terse
from einkd.protocol import ProtocolError, Reassembler, encode_message
from einkd.screens import wifi_qr


class FramingTest(unittest.TestCase):
    def test_roundtrip_multichunk_unicode(self):
        msg = {"id": 7, "cmd": "connect", "ssid": "Café ☕ " * 30, "password": "p" * 63}
        chunks = encode_message(msg, chunk_size=20)
        self.assertGreater(len(chunks), 5)
        self.assertTrue(all(len(c) <= 20 for c in chunks))
        self.assertEqual([c[0] for c in chunks[:-1]], [0] * (len(chunks) - 1))
        self.assertEqual(chunks[-1][0], 1)
        r = Reassembler()
        out = [r.feed(c) for c in chunks]
        self.assertEqual(out[:-1], [None] * (len(chunks) - 1))
        self.assertEqual(out[-1], msg)

    def test_stale_partial_is_dropped(self):
        t = [0.0]
        r = Reassembler(stale_after_s=5, clock=lambda: t[0])
        r.feed(b"\x00{\"junk")
        t[0] = 10
        self.assertEqual(r.feed(b"\x01{\"id\":1}"), {"id": 1})

    def test_rejects_garbage_and_oversize(self):
        r = Reassembler(max_size=10)
        with self.assertRaises(ProtocolError):
            r.feed(b"\x01not json")
        with self.assertRaises(ProtocolError):
            r.feed(b"\x00" + b"x" * 20)
        with self.assertRaises(ProtocolError):
            r.feed(b"\x01[1]")


class NmcliParsingTest(unittest.TestCase):
    def test_split_terse_escapes(self):
        self.assertEqual(split_terse(r"*:My\:Net\\x:6"), ["*", "My:Net\\x", "6"])

    def test_parse_scan_dedupes_and_sorts(self):
        out = "\n".join(
            [
                " :Home:6:2437 MHz:60:WPA2",
                " :Home:36:5180 MHz:80:WPA2",
                "*:Cafe\\:Guest:1:2412 MHz:40:",
                " ::11:2462 MHz:90:WPA2",  # hidden
                " :Corp:44:5220 MHz:70:WPA2 802.1X",
                " :Eink-7F3A:6:2437 MHz:99:WPA2",
            ]
        )
        nets = parse_scan(out, exclude=["Eink-7F3A"])
        self.assertEqual([n.ssid for n in nets], ["Cafe:Guest", "Home", "Corp"])
        self.assertTrue(nets[0].in_use)
        self.assertEqual(nets[0].security, "open")
        self.assertEqual((nets[1].signal, nets[1].channel, nets[1].band), (80, 36, "5"))
        self.assertEqual(nets[2].security, "wpa-eap")

    def test_security_mapping(self):
        cases = {"": "open", "--": "open", "WPA1 WPA2": "wpa-psk", "WPA3": "sae", "WPA2 WPA3": "wpa-psk",
                 "WPA2 802.1X": "wpa-eap", "WEP": "wep", "OWE": "owe"}
        for raw, want in cases.items():
            self.assertEqual(normalize_security(raw), want, raw)

    def test_error_classification(self):
        self.assertEqual(classify_nm_error(4, "Error: Connection activation failed: Secrets were required, but not provided."), "auth_failed")
        self.assertEqual(classify_nm_error(10, "Error: No network with SSID 'x' found."), "not_found")
        self.assertEqual(classify_nm_error(3, "Error: Timeout expired (45 seconds)"), "timeout")
        self.assertEqual(classify_nm_error(4, "IP configuration could not be reserved"), "no_ip")
        self.assertEqual(classify_nm_error(4, "something odd"), "failed")

    def test_keyfile_psk_escaping(self):
        kf = build_keyfile("u-1", "My Net", " pa\\ss;word\n", None, "wpa-psk", True, "wlan0")
        self.assertIn("ssid=77;121;32;78;101;116;\n", kf)
        self.assertIn("id=einkd-My\\sNet\n", kf)
        self.assertIn("psk=\\spa\\\\ss;word\\n\n", kf)
        self.assertIn("hidden=true", kf)
        self.assertIn("key-mgmt=wpa-psk", kf)

    def test_keyfile_variants(self):
        eap = build_keyfile("u", "Corp", "pw", "alice", "wpa-eap", False, "wlan0")
        self.assertIn("[802-1x]", eap)
        self.assertIn("identity=alice", eap)
        self.assertIn("phase2-auth=mschapv2", eap)
        self.assertNotIn("hidden", eap)
        opn = build_keyfile("u", "Cafe", None, None, "open", False, "wlan0")
        self.assertNotIn("[wifi-security]", opn)
        with self.assertRaises(WifiError):
            build_keyfile("u", "Old", "pw", None, "wep", False, "wlan0")

    def test_wifi_qr_escaping(self):
        self.assertEqual(wifi_qr('a;b:"c', "p,w"), 'WIFI:T:WPA;S:a\\;b\\:\\"c;P:p\\,w;;')
        self.assertEqual(wifi_qr("Open", None), "WIFI:T:nopass;S:Open;;")


if __name__ == "__main__":
    unittest.main()

