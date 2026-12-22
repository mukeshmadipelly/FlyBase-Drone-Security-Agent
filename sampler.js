export default function ({parentElement, setTriggerValue}) {
    const root = parentElement;
    const input = root.querySelector("input");
    const video = root.querySelector("video");
    const info = root.querySelector("output");
    const button = root.querySelector("button");
    const once = (name) => new Promise((resolve, reject) => {
        const timer = setTimeout(() => finish(false), 12000);
        const done = () => finish(true);
        const fail = () => finish(false);
        function finish(ok) {
            clearTimeout(timer);
            video.removeEventListener(name, done);
            video.removeEventListener("error", fail);
            if (ok) resolve(); else reject(new Error("Decode failed"));
        }
        video.addEventListener(name, done);
        video.addEventListener("error", fail);
    });
    input.onchange = async () => {
        button.disabled = true;
        if (video.src) URL.revokeObjectURL(video.src);
        video.removeAttribute("src");
        video.hidden = true;
        const file = input.files[0];
        if (!file) return;
        if (file.size > 100 * 1024 * 1024) {
            info.textContent = "Choose a clip under 100 MB.";
            return;
        }
        input.disabled = true;
        try {
            const ready = once("loadeddata");
            video.src = URL.createObjectURL(file);
            await ready;
            if (!(video.duration > 0 && video.duration <= 120 && video.videoWidth > 0)) {
                info.textContent = "Choose a clip up to 120 seconds long.";
                return;
            }
            video.hidden = false;
            info.textContent = Math.ceil(video.duration) + " seconds · Preview stays in this browser.";
            button.disabled = false;
        } catch {
            info.textContent = "This browser could not decode the clip. Try H.264 MP4 or WebM.";
        } finally { input.disabled = false; }
    };
    button.onclick = async () => {
        input.disabled = button.disabled = true;
        video.pause();
        video.controls = false;
        const canvas = document.createElement("canvas");
        const scale = Math.min(1, 704 / Math.max(video.videoWidth, video.videoHeight));
        canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
        canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
        const ctx = canvas.getContext("2d");
        const total = Math.min(10, Math.max(1, Math.ceil(video.duration * 2)));
        const items = [];
        try {
            for (let i = 0; i < total; i++) {
                info.textContent = "Sampling frame " + (i + 1) + " of " + total;
                const seek = once("seeked");
                video.currentTime = (i + 0.5) * video.duration / total;
                await seek;
                ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
                items.push({ms: Math.round(video.currentTime * 1000),
                            jpeg: canvas.toDataURL("image/jpeg", .83).split(",")[1]});
            }
            info.textContent = "Sent " + total + " stills for review.";
            setTriggerValue("samples", items);
        } catch {
            info.textContent = "Sampling failed. Try a shorter clip or a different codec.";
        } finally { input.disabled = button.disabled = false; video.controls = true; }
    };
    return () => { if (video.src) URL.revokeObjectURL(video.src); };
}
