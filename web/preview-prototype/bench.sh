run(){ n=$1; shift; s=$(date +%s.%N); ffmpeg -v error -nostdin -y "$@"; r=$?; e=$(date +%s.%N); echo "$n exit=$r $(echo "$s $e" | awk '{printf "%.1f",$2-$1}')s"; }
P="-c:v libx264 -preset veryfast -crf 26 -g 15 -pix_fmt yuv420p -c:a aac -b:a 128k"
S="scale=w=1280:h=1280:force_original_aspect_ratio=decrease:force_divisible_by=2"
T="zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=mobius,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
run copy_h264_10s -ss 90 -t 10 -i /b.mp4 -map 0:v:0 -map 0:a:0 -vf "$S" $P /o/b.mp4
run copy_hevc_10s -ss 40 -t 10 -i /a.mov -map 0:v:0 -map 0:a:0 -vf "$S" $P /o/a.mp4
run copy_hevc_colour_10s -ss 40 -t 10 -i /a.mov -map 0:v:0 -map 0:a:0 -vf "$S,$T" $P /o/at.mp4
F="scale=640:360:force_original_aspect_ratio=increase,crop=640:360,setsar=1,fps=30,settb=AVTB,format=yuv420p"
J="[0:v]$F[x];[1:v]$F[y];[x][y]xfade=transition=fade:duration=0.5:offset=4.5[v];[0:a:0][1:a:0]acrossfade=d=0.5[a]"
Q="-map [v] -map [a] -c:v libx264 -preset ultrafast -crf 28 -c:a aac"
run render_from_originals_9.5s -ss 90 -t 5 -i /b.mp4 -ss 40 -t 5 -i /a.mov -filter_complex "$J" $Q /o/ro.mp4
run render_from_copies_9.5s -t 5 -i /o/b.mp4 -t 5 -i /o/a.mp4 -filter_complex "$J" $Q /o/rc.mp4
ls -l /o
