"""Unit and cross-module integration tests for BB10 Call Recorder."""
import ast
import ctypes
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import wave

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'device') not in sys.path:
    sys.path.insert(0, str(ROOT / 'device'))

import hardware_io
import native_io as nio
import pcm_mixer
import pps_calls
import qsa_fallback
import service
import wav_writer


class Python32CompatibilityTests(unittest.TestCase):
    def test_device_and_runtime_sources_avoid_py36_syntax(self):
        targets = list((ROOT / 'device').glob('*.py')) + [ROOT / 'mobile/runtime/entry.py']
        self.assertGreaterEqual(len(targets), 6)
        for path in targets:
            source = path.read_text(encoding='utf-8')
            tree = ast.parse(source, filename=str(path))
            for node in ast.walk(tree):
                self.assertNotIsInstance(node, ast.JoinedStr, 'f-string forbidden in Python 3.2: ' + str(path))
                self.assertNotIsInstance(node, ast.AsyncFunctionDef, 'async forbidden in Python 3.2: ' + str(path))


class PpsCallsStateTests(unittest.TestCase):
    def test_ringing_never_starts_recording_until_connected(self):
        ringing_raw = (
            b'callstate::incoming\n'
            b'calltype::voice\n'
            b'callernumber::+12025550134\n'
            b'additional_info:json:{"connection_info":{"connection_type":"ir_92","connection_path":"ims_cellular"}}\n'
        )
        entry = pps_calls.parse_call_entry('call_1', ringing_raw)
        self.assertTrue(entry['is_volte_hint'])
        self.assertFalse(entry['is_emergency'])
        dec = pps_calls.evaluate_recording_decision([entry])
        self.assertFalse(dec['eligible'])
        self.assertEqual(dec['reason'], 'waiting_for_answer')

        entry['state'] = 'connected'
        dec2 = pps_calls.evaluate_recording_decision([entry])
        self.assertTrue(dec2['eligible'])
        self.assertEqual(dec2['reason'], 'connected')

    def test_emergency_calls_always_excluded(self):
        sos = pps_calls.parse_call_entry('sos', b'callstate::connected\ncalltype::emergency\ncallernumber::112\n')
        normal = pps_calls.parse_call_entry('c1', b'callstate::connected\ncalltype::voice\ncallernumber::10000\n')
        dec = pps_calls.evaluate_recording_decision([normal, sos])
        self.assertFalse(dec['eligible'])
        self.assertEqual(dec['reason'], 'emergency_call_excluded')

    def test_number_masking(self):
        self.assertEqual(pps_calls.mask_number('+1 202-555-0178', keep_number=False), '+12****78')
        self.assertEqual(pps_calls.mask_number('+1 202-555-0178', keep_number=True), '+12025550178')


class StreamingWavTests(unittest.TestCase):
    def test_streaming_wav_writes_valid_header_and_stops_on_low_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = str(Path(tmp) / 'sub/sample.wav')
            writer = wav_writer.StreamingWavWriter(out, sample_rate=16000, channels=2, min_free_bytes=1024)
            pcm = struct.pack('<4h', 1000, -1000, 2000, -2000) * 4000
            self.assertTrue(writer.write_pcm(pcm))
            writer.close()
            with wave.open(out, 'rb') as wf:
                self.assertEqual(wf.getnchannels(), 2)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 16000)
                self.assertEqual(wf.getnframes(), 8000)

            empty_out = str(Path(tmp) / 'empty.wav')
            empty_writer = wav_writer.StreamingWavWriter(empty_out, sample_rate=16000, channels=1, min_free_bytes=1024)
            empty_writer.close(remove_if_empty=True)
            self.assertFalse(Path(empty_out).exists())


class QsaAndMixerTests(unittest.TestCase):
    def test_qsa_abi_and_gain_saturation(self):
        self.assertEqual(ctypes.sizeof(qsa_fallback.QsaParams), 752)
        self.assertEqual(qsa_fallback.QsaParams.block.offset, 488)
        raw = struct.pack('<4h', 0, 1000, 10000, -10000)
        boosted = qsa_fallback.apply_dc_block_and_gain(raw, gain_num=8, gain_den=1)
        vals = struct.unpack('<4h', boosted)
        self.assertEqual(vals[2], 32767)
        self.assertEqual(vals[3], -32768)

        stereo_48k = struct.pack('<12h', 300, 300, 600, 600, 900, 900, -300, -300, -600, -600, -900, -900)
        mono_16k = qsa_fallback.decimate_48k_stereo_to_16k_mono(stereo_48k)
        self.assertEqual(struct.unpack('<2h', mono_16k), (600, -600))

    def test_upsample_interleave_and_ring_cursor(self):
        pcm_8k = struct.pack('<3h', 100, 300, 500)
        pcm_16k = pcm_mixer.upsample_8k_to_16k(pcm_8k)
        self.assertEqual(struct.unpack('<6h', pcm_16k), (100, 200, 300, 400, 500, 500))

        near = struct.pack('<4h', 10, 20, 30, 40)
        far = struct.pack('<2h', -10, -20)
        stereo, rem_n, rem_f = pcm_mixer.align_and_interleave(near, far, mode='stereo')
        self.assertEqual((rem_n, rem_f), (b'', b''))
        self.assertEqual(struct.unpack('<8h', stereo), (10, -10, 20, -20, 30, 0, 40, 0))

        # Verify RingSliceCursor over a wrap-around circular buffer
        ring_mem = bytearray(32 + 65536)
        struct.pack_into('<8I', ring_mem, 0, 1, 65000, 16000, 1, 4, 1, 100, 1)
        cursor = pcm_mixer.RingSliceCursor()
        first = cursor.poll(lambda off, n: bytes(ring_mem[off:off + n]), 0)
        self.assertEqual(first['pcm'], b'')

        payload = bytes((i & 0xff) for i in range(1200))
        for idx, b in enumerate(payload):
            ring_mem[32 + ((65000 + idx) & 0xffff)] = b
        struct.pack_into('<8I', ring_mem, 0, 2, 66200, 16000, 1, 4, 1, 102, 2)
        second = cursor.poll(lambda off, n: bytes(ring_mem[off:off + n]), 0)
        self.assertEqual(second['pcm'], payload)


class ServiceConfigAndIndexTests(unittest.TestCase):
    def test_config_volte_tap_and_recording_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = str(Path(tmp) / 'rec')
            volte = str(Path(tmp) / 'volte')
            Path(volte).mkdir()
            voice = str(Path(tmp) / 'voice')
            with mock.patch.object(service, 'INTERNAL_VOICE_DIR', voice), \
                 mock.patch.object(service, 'SDCARD_ROOT', str(Path(tmp) / 'nosd')):
                cfg = service.load_config(base=base)
                self.assertTrue(cfg['enabled'])
                self.assertEqual(cfg['trigger_mode'], 'auto')
                self.assertFalse(cfg['led_indicator'])

                cfg = service.save_config({
                    'trigger_mode': 'manual',
                    'led_indicator': True,
                    'consent_acknowledged': True,
                }, base=base)
                self.assertEqual(cfg['trigger_mode'], 'manual')
                self.assertTrue(cfg['led_indicator'])
                self.assertTrue(cfg['consent_acknowledged'])

                tap = service.set_volte_tap(True, volte_base=volte)
                self.assertTrue(tap['volte_tap_configured'])
                tap_off = service.set_volte_tap(False, volte_base=volte)
                self.assertFalse(tap_off['volte_tap_configured'])

                wav_file = str(Path(voice) / '20261118_120000_abcd.wav')
                w = wav_writer.StreamingWavWriter(wav_file, sample_rate=16000, channels=1, min_free_bytes=1024)
                w.write_pcm(b'\x01\x00' * 1600)
                w.close()
                service.append_recording_index(voice, {
                    'id': '20261118_120000_abcd',
                    'path': wav_file,
                    'filename': '20261118_120000_abcd.wav',
                    'started_at': 1700000000,
                    'duration_sec': 0.1,
                    'engine': 'volte_digital',
                })
                listed = service.list_recordings(base=base)
                self.assertEqual(len(listed['recordings']), 1)
                deleted = service.delete_recording('20261118_120000_abcd', base=base)
                self.assertTrue(deleted['deleted'])
                self.assertEqual(len(service.list_recordings(base=base)['recordings']), 0)


class HardwareButtonAndLedTests(unittest.TestCase):
    def test_parse_button_events_and_double_press_detector(self):
        raw = b'@status\n[n]bid_plus::b_down\nbid_playpause::b_down\nbid_playpause::b_up\n'
        parsed = hardware_io.parse_button_events(raw)
        self.assertEqual(parsed, [
            ('bid_plus', 'b_down'),
            ('bid_playpause', 'b_down'),
            ('bid_playpause', 'b_up'),
        ])

        det = hardware_io.MuteDoublePressDetector()
        # Single press does not trigger
        self.assertFalse(det.feed_raw(b'bid_playpause::b_down\n', now=10.00))
        self.assertFalse(det.feed_raw(b'bid_playpause::b_up\n', now=10.06))
        # Contact bounce (< 50 ms) does not trigger
        self.assertFalse(det.feed_raw(b'bid_playpause::b_down\n', now=10.02))
        self.assertFalse(det.feed_raw(b'bid_playpause::b_up\n', now=10.08))
        # Slow second press (> 650 ms) resets window without triggering
        self.assertFalse(det.feed_raw(b'bid_playpause::b_down\n', now=11.00))
        self.assertFalse(det.feed_raw(b'bid_playpause::b_up\n', now=11.05))
        # Repeated b_down without b_up does not trigger
        self.assertFalse(det.feed_raw(b'bid_playpause::b_down\n', now=12.00))
        self.assertFalse(det.feed_raw(b'bid_playpause::b_down\n', now=12.20))
        self.assertFalse(det.feed_raw(b'bid_playpause::b_up\n', now=12.22))
        # Valid double-press within 50..650 ms triggers once
        self.assertTrue(det.feed_raw(b'bid_playpause::b_down\n', now=12.30))
        self.assertFalse(det.feed_raw(b'bid_playpause::b_up\n', now=12.35))
        # Immediate third press is suppressed by cooldown
        self.assertFalse(det.feed_raw(b'bid_playpause::b_down\n', now=12.45))

    def test_led_pps_encoding_and_controller(self):
        req = hardware_io.encode_led_request()
        self.assertEqual(
            req,
            b'msg::requestLED\ndat:json:{"blinkCount":0,"color":"cyan","id":"bb10_call_recorder"}\n',
        )
        can = hardware_io.encode_led_cancel()
        self.assertEqual(
            can,
            b'msg::cancelLED\ndat:json:{"id":"bb10_call_recorder"}\n',
        )

        with tempfile.TemporaryDirectory() as tmp:
            led_file = str(Path(tmp) / 'led_control')
            Path(led_file).write_bytes(b'')
            ctl = hardware_io.RecordingLedController(pps_path=led_file)
            self.assertTrue(ctl.set_active(True))
            # Idempotent repeated activation writes only once
            self.assertTrue(ctl.set_active(True))
            self.assertTrue(ctl.set_active(False))
            ctl.close()
            written = Path(led_file).read_bytes()
            self.assertIn(b'msg::requestLED', written)
            self.assertIn(b'"color":"cyan"', written)
            self.assertIn(b'msg::cancelLED', written)

    def test_daemon_mute_double_press_toggles_recording_and_led(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = str(Path(tmp) / 'rec')
            voice = str(Path(tmp) / 'voice')
            service.save_config({
                'enabled': True,
                'trigger_mode': 'manual',
                'led_indicator': True,
                'consent_acknowledged': True,
            }, base=base)

            led_states = []

            class FakeLed(object):
                def cancel_stale(self):
                    led_states.append('cancel_stale')

                def set_active(self, active, color=None):
                    led_states.append(bool(active))
                    return True

                def close(self):
                    led_states.append('close')

            # Loop 1: no toggle -> stays idle; wait_or_sleep returns True (double-press!) -> sets force_on
            # Loop 2: starts recording + turns LED on + writes 1 chunk
            # Loop 3: poll() returns True (second double-press!) -> stops recording + turns LED off
            poll_seq = iter([False, False, True, False])
            wait_seq = iter([True, False, False])

            class FakeButtons(object):
                def poll(self, now=None):
                    return next(poll_seq, False)

                def wait_or_sleep(self, timeout):
                    return next(wait_seq, False)

                def reset(self):
                    pass

                def close(self):
                    pass

            class FakeQsa(object):
                def start(self):
                    pass

                def read_chunk(self, apply_gain=True):
                    return b'\x10\x00' * 160

                def close(self):
                    pass

            connected_snap = {
                'source': '/fake',
                'calls': [{
                    'id': 'c1',
                    'state': 'connected',
                    'calltype': 'voice',
                    'is_emergency': False,
                    'connection_type': 'ir_92',
                    'connection_path': 'ims_cellular',
                    'is_volte_hint': True,
                    'number': '10000',
                }],
            }

            with mock.patch.object(service, 'INTERNAL_VOICE_DIR', voice), \
                 mock.patch.object(service, 'SDCARD_ROOT', str(Path(tmp) / 'nosd')), \
                 mock.patch.object(service.hardware_io, 'ButtonMonitor', FakeButtons), \
                 mock.patch.object(service.hardware_io, 'RecordingLedController', FakeLed), \
                 mock.patch.object(service.qsa_fallback, 'QsaMicCapture', FakeQsa), \
                 mock.patch.object(service.pps_calls, 'read_calls_snapshot', return_value=connected_snap), \
                 mock.patch.object(service.wav_writer, 'MIN_FREE_BYTES', 1024, create=True), \
                 mock.patch.object(service.time, 'sleep', return_value=None):
                rc = service.run_daemon(base=base, max_loops=3)
                self.assertEqual(rc, 0)
                self.assertEqual(led_states[0], 'cancel_stale')
                self.assertIn(True, led_states)
                self.assertEqual(led_states[-1], 'close')
                # Verify a WAV recording was created and indexed during the toggled-on loop
                recs = service.list_recordings(base=base)['recordings']
                self.assertEqual(len(recs), 1)


class RecorderI18nTests(unittest.TestCase):
    def test_service_language_config_allows_auto_and_community_codes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = str(Path(tmp) / 'rec')
            cfg0 = service.load_config(base=base)
            self.assertEqual(cfg0['language'], 'auto')
            cfg_vi = service.save_config({'language': 'vi'}, base=base)
            self.assertEqual(cfg_vi['language'], 'vi')
            cfg_bad = service.save_config({'language': '../evil'}, base=base)
            self.assertEqual(cfg_bad['language'], 'auto')

    def test_desktop_i18n_packs_and_synthetic_vi_drop_in(self):
        import json
        tools_dir = str(ROOT / 'tools')
        if tools_dir not in sys.path:
            sys.path.insert(0, tools_dir)
        import gui

        packs = gui.load_desktop_packs(ROOT / 'i18n/desktop')
        self.assertIn('en', packs)
        self.assertIn('zh', packs)
        self.assertEqual(gui.resolve_lang_tag('fr-FR', packs), 'en')
        self.assertEqual(gui.resolve_lang_tag('zh_TW', packs), 'zh')

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            (tdir / 'en.json').write_text((ROOT / 'i18n/desktop/en.json').read_text(encoding='utf-8'), encoding='utf-8')
            (tdir / 'vi.json').write_text(json.dumps({
                '_meta': {'code': 'vi', 'name': 'Vietnamese', 'native_name': 'Tiếng Việt', 'direction': 'ltr'},
                'strings': {'check_btn': 'Kiểm tra điện thoại'},
            }, ensure_ascii=False), encoding='utf-8')
            vi_packs = gui.load_desktop_packs(tdir)
            self.assertEqual(gui.resolve_lang_tag('vi-VN', vi_packs), 'vi')
            self.assertEqual(gui.format_str(vi_packs, 'vi', 'check_btn'), 'Kiểm tra điện thoại')
            self.assertEqual(gui.format_str(vi_packs, 'vi', 'choose_ssh_btn'), packs['en']['strings']['choose_ssh_btn'])
            self.assertEqual(gui.sorted_pack_codes(vi_packs), ['en', 'vi'])


if __name__ == '__main__':
    unittest.main()
