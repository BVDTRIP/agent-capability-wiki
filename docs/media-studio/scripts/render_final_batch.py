"""Render and audit the complete demo matrix, keeping previous exports intact."""
from __future__ import annotations
import argparse
import json
import re
import shutil
import subprocess
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[1] / "remotion"
ASPECTS = {"16x9": (1920,1080), "9x16": (1080,1920), "4x5": (1080,1350), "1x1": (1080,1080)}
FEATURES = {
    "01-quick-start": 720, "02-skill-discovery": 600,
    "03-agent-integration": 780, "04-graph-navigation": 540,
    "05-capability-wiki": 600, "06-skill-memory": 600,
    "07-discovery-assist": 660, "08-dashboard": 600,
}
JOBS = [("teaser", a, 405) for a in ("16x9","9x16")]
JOBS += [("showcase", a, 1620) for a in ASPECTS]
JOBS += [(name, a, n) for name,n in FEATURES.items() for a in ("16x9","9x16")]

def run(args, log, check=True):
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as f:
        p = subprocess.run([str(x) for x in args], cwd=STUDIO, stdout=f, stderr=subprocess.STDOUT)
    if check and p.returncode:
        raise RuntimeError(f"Exit {p.returncode}; see {log}")
    return p.returncode

def verify(path, aspect, frames):
    result = subprocess.run(
        ["ffprobe","-v","error","-count_frames","-show_entries",
         "stream=codec_type,width,height,r_frame_rate,nb_read_frames,sample_rate,channels:format=duration",
         "-of","json",str(path)], capture_output=True, text=True, check=True)
    info = json.loads(result.stdout)
    video = next(s for s in info["streams"] if s["codec_type"] == "video")
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    if (video["width"],video["height"]) != ASPECTS[aspect] or video["r_frame_rate"] != "30/1":
        raise RuntimeError(f"Unexpected video format: {path}")
    if int(video["nb_read_frames"]) != frames or abs(float(info["format"]["duration"])-frames/30)>0.05:
        raise RuntimeError(f"Unexpected frame count or duration: {path}")
    if audio["sample_rate"] != "48000" or audio["channels"] != 2:
        raise RuntimeError(f"Unexpected audio format: {path}")
    return info

def encode(src, dst, args, log):
    dst.parent.mkdir(parents=True, exist_ok=True)
    temporary = dst.with_name(dst.stem+".partial"+dst.suffix)
    run(["ffmpeg","-nostdin","-y","-v","error","-i",src,*args,temporary], log)
    temporary.replace(dst)

def atomic_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data,indent=2),encoding="utf-8")
    tmp.replace(path)

def scene_events(name, frames, path):
    source = STUDIO/"src"/("CapWiki"+name.capitalize()+".tsx")
    sequences = [(int(f),int(n),label) for f,n,label in re.findall(
        r'<Sequence from=\{(\d+)\} durationInFrames=\{(\d+)\}>\s*<(\w+)',
        source.read_text(encoding="utf-8"))]
    if not sequences or sequences[0][0]!=0 or sequences[-1][0]+sequences[-1][1]!=frames:
        raise RuntimeError(f"Timeline incomplete: {source}")
    if not all(f+n==next_f for (f,n,_),(next_f,_,_) in zip(sequences,sequences[1:])):
        raise RuntimeError(f"Timeline discontinuity: {source}")
    path.parent.mkdir(parents=True,exist_ok=True)
    atomic_json(path,{"source":source.name,"events":[
        {"type":"show","frame":f,"label":label} for f,_,label in sequences if f]})

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--look",type=Path,required=True)
    parser.add_argument("--only",action="append",default=[],help="Composition ID to render; repeatable")
    parser.add_argument("--force",action="store_true",help="Replace selected outputs after validating a new render")
    args = parser.parse_args()
    known = {f"{name}-{a}" for name,a,_ in JOBS}
    if set(args.only)-known:
        parser.error(f"Unknown compositions: {set(args.only)-known}")
    out = args.out.resolve()
    out.mkdir(parents=True,exist_ok=True)
    logs = out/"qa"/"logs"
    logs.mkdir(parents=True,exist_ok=True)
    index = out/"qa"/"render-matrix.json"
    records = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
    cli = STUDIO/"node_modules/@remotion/cli/remotion-cli.js"
    for name, aspect, frames in JOBS:
        ident = f"{name}-{aspect}"
        if args.only and ident not in args.only:
            continue
        feature = name in FEATURES
        raw = out/"public"/("features-raw" if feature else "raw")/(ident+".mp4")
        web = out/"public"/("features" if feature else "web")/(ident+".mp4")
        raw.parent.mkdir(parents=True,exist_ok=True)
        print(f"START {ident}",flush=True)
        crf = 16 if name=="showcase" and aspect in ("16x9","9x16") else 20
        if args.force or not raw.exists():
            temporary = raw.with_name(raw.stem+".partial.mp4")
            run(["node",cli,"render","src/index.ts",ident,temporary,
                 f"--public-dir={STUDIO/'public'}","--codec=h264",f"--crf={crf}",
                 "--audio-codec=aac","--concurrency=6"], logs/(ident+"-render.log"))
            verify(temporary,aspect,frames)
            temporary.replace(raw)
        raw_info=verify(raw,aspect,frames)
        if name=="showcase" and aspect in ("16x9","9x16"):
            hq=out/"public"/"hq"/raw.name
            hq.parent.mkdir(parents=True,exist_ok=True)
            if args.force or not hq.exists():
                hq_temp=hq.with_name(hq.stem+".partial.mp4")
                shutil.copy2(raw,hq_temp)
                verify(hq_temp,aspect,frames)
                hq_temp.replace(hq)
            verify(hq,aspect,frames)
        if args.force or not web.exists():
            encode(raw,web,["-c:v","libx264","-preset","fast","-crf","25",
                            "-maxrate","1800k","-bufsize","3600k","-pix_fmt","yuv420p",
                            "-movflags","+faststart","-c:a","aac","-b:a","128k"],logs/(ident+"-encode.log"))
        web_info=verify(web,aspect,frames)
        qa_dir=out/"qa"/ident
        qa_rc=run(["python",args.look,web,"--out",qa_dir,"--expect",str(frames/30),
                   "--expect-audio","--strict"],logs/(ident+"-qa.log"),check=False)
        gate_file=qa_dir/"gates.json"
        if not gate_file.is_file():
            raise RuntimeError(f"QA failed to write evidence: {ident}")
        gates=json.loads(gate_file.read_text(encoding="utf-8"))
        detector_exit=qa_rc
        if name in ("teaser","showcase"):
            timeline_dir=out/"qa"/"timeline-crosscheck"/ident
            events=timeline_dir/"events.json"
            scene_events(name,frames,events)
            qa_rc=run(["python",args.look,web,"--out",timeline_dir,"--events",events,
                       "--expect",str(frames/30),"--expect-audio","--strict"],
                      logs/(ident+"-timeline-qa.log"),check=False)
            gates=json.loads((timeline_dir/"gates.json").read_text(encoding="utf-8"))
        records[ident]={"raw":str(raw.relative_to(out)),"web":str(web.relative_to(out)),
                        "raw_probe":raw_info,"web_probe":web_info,"qa_exit":qa_rc,"detector_qa_exit":detector_exit,
                        "gates":gates["gates"]}
        atomic_json(index,records)
        print(f"DONE {ident} QA={qa_rc} {len(records)}/{len(JOBS)}",flush=True)
    if len(records)!=len(JOBS):
        print(f"Partial render matrix {len(records)}/{len(JOBS)}; previews not regenerated.",flush=True)
        return
    preview=out/"previews"
    preview.mkdir(exist_ok=True)
    hero=out/"public/raw/teaser-16x9.mp4"
    encode(hero,preview/"showcase-preview.webp",
           ["-an","-vf","fps=12,scale=960:-2:flags=lanczos","-c:v","libwebp_anim",
            "-lossless","0","-q:v","55","-compression_level","6","-loop","0"],logs/"hero-webp.log")
    encode(hero,preview/"showcase-preview.gif",
           ["-an","-filter_complex","fps=8,scale=640:-2:flags=lanczos,split[a][b];[a]palettegen=max_colors=96[p];[b][p]paletteuse=dither=bayer:bayer_scale=3","-loop","0"],logs/"hero-gif.log")
    for name in FEATURES:
        encode(out/"public/features-raw"/(name+"-16x9.mp4"),preview/(name+".webp"),
               ["-an","-vf","fps=8,scale=640:-2:flags=lanczos","-c:v","libwebp_anim",
                "-lossless","0","-q:v","40","-compression_level","6","-loop","0"],logs/(name+"-webp.log"))
    encode(out/"public/raw/showcase-16x9.mp4",preview/"showcase-poster-dark.png",
           ["-ss","10.3","-frames:v","1","-vf","scale=1280:-2"],logs/"poster-dark.log")
    encode(preview/"showcase-poster-dark.png",preview/"showcase-poster-light.png",
           ["-vf","pad=iw+96:ih+96:48:48:color=0xedf5fa","-frames:v","1"],logs/"poster-light.log")
    encode(out/"public/raw/showcase-9x16.mp4",preview/"showcase-poster-vertical.png",
           ["-ss","10.3","-frames:v","1","-vf","scale=540:-2"],logs/"poster-vertical.log")
    print(f"RENDER MATRIX COMPLETE {len(records)}/{len(JOBS)}; QA failures: {sum(r['qa_exit']!=0 for r in records.values())}",flush=True)

if __name__=="__main__":
    main()
