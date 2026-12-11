const deleteButton = document.getElementById("delete-btn");
const deleteStatus = document.getElementById("delete-status");

const deleteVideoId =
    document.getElementById("watch-panel").dataset.videoId;


deleteButton.addEventListener("click", async () => {
    const confirmed = window.confirm(
        "Are you sure you want to delete this video? " +
        "This action cannot be undone."
    );

    if (!confirmed) {
        return;
    }

    deleteButton.disabled = true;
    deleteStatus.textContent = "Deleting video...";

    try {
        const response = await fetch(
            `/api/videos/${encodeURIComponent(deleteVideoId)}`,
            {
                method: "DELETE"
            }
        );

        if (!response.ok) {
            const data = await response.json();

            throw new Error(
                data.error || "Failed to delete video"
            );
        }

        deleteStatus.textContent = "Video deleted!";

        window.location.href = "/";

    } catch (error) {
        deleteStatus.textContent = error.message;

        deleteButton.disabled = false;
    }
});