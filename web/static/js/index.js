const videoGrid = document.getElementById("video-grid");
const videoStatus = document.getElementById("video-status");


function formatDuration(seconds) {
    const total = Math.floor(seconds);
    const hours = Math.floor(total / 3600);
    const minutes = Math.floor((total % 3600) / 60);
    const secs = total % 60;

    const mm = String(minutes).padStart(2, "0");
    const ss = String(secs).padStart(2, "0");

    if (hours > 0) {
        return `${hours}:${mm}:${ss}`;
    }

    return `${minutes}:${ss}`;
}


function createVideoCard(video) {
    const card = document.createElement("a");

    card.className = "video-card";
    card.href = `/watch/${encodeURIComponent(video.video_id)}`;

    const thumbnail = document.createElement("div");
    thumbnail.className = "thumbnail";

    const image = document.createElement("img");
    image.src = video.thumbnail_url;
    image.alt = video.title;
    image.loading = "lazy";

    image.addEventListener("error", () => {
        image.remove();

        const placeholder = document.createElement("span");
        placeholder.textContent = "▶";

        thumbnail.prepend(placeholder);
    });

    thumbnail.appendChild(image);

    const duration = document.createElement("span");
    duration.className = "video-duration";
    duration.textContent = formatDuration(video.duration_sec);

    thumbnail.appendChild(duration);

    const title = document.createElement("h3");
    title.textContent = video.title;

    const info = document.createElement("p");
    info.textContent = `${video.views} views`;

    card.append(thumbnail, title, info);

    return card;
}


async function loadVideos() {
    try {
        const response = await fetch("/api/videos");
        const data = await response.json();

        if (!response.ok) {
            throw new Error(data.error || "Failed to load videos");
        }

        videoGrid.replaceChildren();

        if (data.videos.length === 0) {
            videoStatus.textContent = "No videos available.";
            return;
        }

        for (const video of data.videos) {
            videoGrid.appendChild(createVideoCard(video));
        }

        videoStatus.textContent = "";

    } catch (error) {
        videoStatus.textContent = error.message;
    }
}

loadVideos();