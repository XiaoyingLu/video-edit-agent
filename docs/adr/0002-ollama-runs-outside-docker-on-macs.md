# Ollama runs outside Docker on Macs

On a Mac, people install Ollama on the Mac itself, and everything else stays in Docker. On Windows and Linux, Ollama stays in Docker too. We chose this because containers on a Mac can't use the GPU. On an M3 Mac with 16 GB, analyzing one Scene on the CPU in Docker took about 5 minutes 40 seconds, against a target of about 30 seconds.

## Considered Options

- **Keep everything in Docker.** One install and the same setup on every computer, but every model runs on the CPU on a Mac.
- **Run everything outside Docker on a Mac.** Captions might use the GPU too, but people would have to install Python, FFmpeg and Node as well as Ollama.

## Consequences

- Mac users need both Docker and Ollama. The editor tells them when Ollama is missing or stopped, and never switches to the CPU silently.
- Captions still run on the CPU, because Whisper stays in the app's container.
- The same model name can run on a different engine on a Mac than in Docker, so models need testing on both.
- The app's memory check sees Docker's memory, not the memory Ollama uses on a Mac, so it can't be relied on there.
- We expect the GPU to meet the target but haven't measured it yet. If it doesn't, this decision is worth reopening.
