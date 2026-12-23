# PROTOTYPE: makes an 18-second stand-in song, so it has to repeat during the film.
import array, math, wave
R=44100; out=array.array('h')
chords=[(220,277.2,329.6),(185,220,277.2),(146.8,220,293.7),(164.8,246.9,329.6)]
for i in range(R*18):
    t=i/R; c=chords[int(t/2.25)%4]; b=t%0.5625; s=sum(math.sin(6.2832*f*t) for f in c)*.09
    s+=math.sin(6.2832*c[int(t/.5625)%3]*2*t)*math.exp(-6*b)*.22
    v=int(32000*s); out.extend((v,v))
with wave.open('media/song.wav','wb') as w: w.setnchannels(2); w.setsampwidth(2); w.setframerate(R); w.writeframes(out.tobytes())
