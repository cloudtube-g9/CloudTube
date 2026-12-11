const watchPanel = document.getElementById("watch-panel");
const player = document.getElementById("player");
const qualitySelect = document.getElementById("quality");
const playerStatus = document.getElementById("player-status");
const viewCount = document.getElementById("view-count");

const videoId = watchPanel.dataset.videoId;
const playlistUrl = watchPanel.dataset.playlistUrl;

let hls = null;
let viewRecorded = false;
let recordingView = false;


function initializePlayer() {
    if (typeof Hls !== "undefined" && Hls.isSupported()) {
        hls = new Hls();

        hls.loadSource(playlistUrl);
        hls.attachMedia(player);

        hls.on(Hls.Events.MANIFEST_PARSED, () => {
            qualitySelect.replaceChildren();

            const autoOption = new Option("Auto", "-1");
            qualitySelect.add(autoOption);

            hls.levels.forEach((level, index) => {
                const option = new Option(
                    `${level.height}p`,
                    String(index)
                );

                qualitySelect.add(option);
            });

            qualitySelect.value = "-1";
            qualitySelect.disabled = false;

            playerStatus.textContent = "";
        });

        hls.on(Hls.Events.ERROR, (event, data) => {
            if (data.fatal) {
                playerStatus.textContent =
                    `Playback error: ${data.details}`;

                hls.destroy();
                qualitySelect.disabled = true;
            }
        });

    } else if (
        player.canPlayType("application/vnd.apple.mpegurl")
    ) {
        player.src = playlistUrl;

        player.addEventListener("loadedmetadata", () => {
            playerStatus.textContent = "";
        });

        player.addEventListener("error", () => {
            playerStatus.textContent = "Failed to load video";
        });

    } else {
        playerStatus.textContent =
            "HLS playback is not supported by this browser.";
    }
}


qualitySelect.addEventListener("change", () => {
    if (hls !== null) {
        hls.currentLevel = Number(qualitySelect.value);
    }
});


async function recordView() {
    if (viewRecorded || recordingView) {
        return;
    }

    recordingView = true;

    try {
        const response = await fetch(
            `/api/videos/${encodeURIComponent(videoId)}/view`,
            {
                method: "POST"
            }
        );

        if (!response.ok) {
            throw new Error("Failed to record view");
        }

        viewRecorded = true;

        const views = Number(viewCount.dataset.views) + 1;

        viewCount.dataset.views = String(views);
        viewCount.textContent = `${views} views`;

    } catch (error) {
        console.error(error);

    } finally {
        recordingView = false;
    }
}


player.addEventListener("playing", recordView);

window.addEventListener("pagehide", () => {
    if (hls !== null) {
        hls.destroy();
    }
});

initializePlayer();