import os, sys, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"skills/private-library/assets/library/_系统"))
import ocr_backend as o
class OCRTests(unittest.TestCase):
 def engines(self, *names):
  return {n:{"available":n in names,"path":"test","local":n!="mistral"} for n in ("mineru","marker","vision","mistral")}
 def test_auto_never_cloud(self):
  with patch.dict(os.environ,{"MISTRAL_API_KEY":"test","PRIVATE_LIBRARY_OCR":"mistral"}), patch.object(o,"detect_available_engines",return_value=self.engines("mistral")), patch.object(o,"_run_mistral_ocr") as cloud:
   self.assertIsNone(o.resolve_engine("auto"));self.assertIsNone(o.resolve_engine(""))
   with self.assertRaises(RuntimeError):o.ocr_pdf(Path("sample.pdf"))
   cloud.assert_not_called()
 def test_priority(self):
  for names,expected in [(("mineru","marker","vision","mistral"),"mineru"),(("marker","vision"),"marker"),(("vision",),"vision")]:
   with patch.object(o,"detect_available_engines",return_value=self.engines(*names)):self.assertEqual(o.resolve_engine(),expected)
 def test_none(self):
  with patch.object(o,"detect_available_engines") as detect:self.assertIsNone(o.resolve_engine("none"));detect.assert_not_called()
 def test_explicit_cloud(self):
  with patch.object(o,"detect_available_engines",return_value=self.engines("mistral")),patch.object(o,"_run_mistral_ocr",return_value=(["sample"],"PDF")) as cloud:
   self.assertEqual(o.ocr_pdf(Path("sample.pdf"),"mistral")["engine"],"mistral");cloud.assert_called_once()
 def test_missing_key(self):
  with patch.dict(os.environ,{"MISTRAL_API_KEY":""}):
   with self.assertRaises(RuntimeError):o._run_mistral_ocr(Path("missing.pdf"))
 def test_no_fallback(self):
  with patch.object(o,"detect_available_engines",return_value=self.engines("vision","mistral")),patch.object(o,"_run_apple_vision",side_effect=RuntimeError("failed")),patch.object(o,"_run_mistral_ocr") as cloud:
   with self.assertRaises(RuntimeError):o.ocr_pdf(Path("sample.pdf"))
   cloud.assert_not_called()
 def test_mineru_local_backend_no_retry(self):
  with patch.object(o.subprocess,"run") as run:
   run.return_value.returncode=1
   with self.assertRaises(RuntimeError):o._run_mineru(Path("sample.pdf"),"mineru")
   self.assertEqual(run.call_count,1);self.assertEqual(run.call_args.args[0][-2:],["-b","pipeline"])
