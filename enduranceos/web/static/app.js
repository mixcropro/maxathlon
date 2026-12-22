if ("serviceWorker" in navigator) navigator.serviceWorker.register("/static/sw.js");

const chatHistory = document.getElementById("chat-history");
if (chatHistory) chatHistory.scrollTop = chatHistory.scrollHeight;

document.querySelectorAll(".compact-in").forEach((inp) => {
  inp.addEventListener("input", () => {
    const j = inp.dataset.row;
    const kind = inp.dataset.kind;
    const prefix = kind === "reps" ? `r${j}_` : `w${j}_`;
    const parts = inp.value.split("/").map((s) => s.trim()).filter(Boolean);
    const fields = [...document.querySelectorAll(`input[name^="${prefix}"]`)];
    const targetInput = document.querySelector(`input[name="target_sets${j}"]`);
    const targetSets = Number(targetInput ? targetInput.value : 1) || 1;
    const limit = parts.length === 1 && kind === "reps" ? targetSets : parts.length;
    fields.forEach((f, idx) => {
      if (idx >= limit) {
        if (kind === "reps") f.value = "";
        return;
      }
      f.value = parts[idx] ?? parts[parts.length - 1] ?? "";
    });
  });
});
