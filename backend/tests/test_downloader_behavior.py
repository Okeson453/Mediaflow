import json
from pathlib import Path
from types import SimpleNamespace

def test_ytdlp_download_uses_facebook_proxy_and_download_limits(monkeypatch,tmp_path):
    import sys
    from types import SimpleNamespace as NS
    monkeypatch.setitem(sys.modules,"yt_dlp",NS(YoutubeDL=object))
    from app.services import downloader
    captured={}
    class FakeYoutubeDL:
        def __init__(self,options): captured["options"]=options; self.path=tmp_path/"source.mp4"
        def __enter__(self): return self
        def __exit__(self,*args): pass
        def extract_info(self,url,download):
            captured["url"]=url; captured["download"]=download
            self.path.write_bytes(b"fake-video")
            return {"title":"Source title","description":"Source description"}
        def prepare_filename(self,info): return str(self.path)
    monkeypatch.setattr(downloader.yt_dlp,"YoutubeDL",FakeYoutubeDL)
    monkeypatch.setattr(downloader,"validate_source_url_egress",lambda url,timeout: captured.update(preflight=url))
    settings=SimpleNamespace(media_root=str(tmp_path),min_free_disk_gb=0,max_download_bytes=100000,
        ytdlp_egress_proxy="http://fb-egress-proxy:3128",download_rate_limit_bytes=0,
        ytdlp_cookies_file=None,dns_timeout_seconds=5)
    monkeypatch.setattr(downloader,"get_settings",lambda:settings)
    def fake_run(args,**kwargs):
        if "ffprobe" in args[0]:
            return SimpleNamespace(stdout=json.dumps({"streams":[{"codec_type":"video","codec_name":"h264","width":1280,"height":720}],"format":{"duration":"1200","bit_rate":"1000"}}))
        return SimpleNamespace(stdout="")
    monkeypatch.setattr(downloader.subprocess,"run",fake_run)
    result=downloader.download("job-1","https://www.facebook.com/watch/?v=123", "user-1")
    assert captured["preflight"]==captured["url"]
    assert captured["download"] is True
    assert captured["options"]["proxy"]=="http://fb-egress-proxy:3128"
    assert captured["options"]["noplaylist"] is True
    assert captured["options"]["max_filesize"]==100000
    assert Path(result["media_path"]).is_file()
    assert (tmp_path / "users" / "user-1" / "jobs" / "job-1").is_dir()
