"""Rebuild the original miniature and the matching README still."""
import subprocess
from pathlib import Path

import imageio_ffmpeg
from iori import arrange, demo, engrave, render


def make():
    out = Path(__file__).resolve().parent
    for mode in ("solo","duet"):
        source = demo.seaside()
        settings = dict(bpm=84,mode=mode,pedal=True,style="lyrical" if mode=="solo" else "classical",
                        difficulty="medium",span=12,energy=60,density=56)
        score = dict(title="潮汐来信",bpm=84,settings=settings,notes=arrange.arrange(source,settings,[]))
        (out / f"{mode}.pdf").write_bytes(engrave.pdf(score))
        (out / f"{mode}.mid").write_bytes(render.midi(score))
        if mode == "duet":
            target=out/"tide.mp4"
            render.video(score,target,1080)
            subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-loglevel","error","-y",
                            "-ss","6","-i",str(target),"-vf","scale=1280:-1",
                            "-frames:v","1",str(out/"tide.png")],check=True)


if __name__=="__main__":
    make()
