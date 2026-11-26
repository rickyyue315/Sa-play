(() => {
  "use strict";

  // ---------------------------------------------------------- upload dialog
  const uploadDialog = document.getElementById("upload-dialog");
  const uploadOpeners = document.querySelectorAll("[data-open-upload]");
  const uploadClosers = document.querySelectorAll("[data-close-upload]");

  const openDialog = (dialog) => {
    if (!dialog) return;
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  };

  if (uploadDialog) {
    uploadOpeners.forEach((btn) => btn.addEventListener("click", () => openDialog(uploadDialog)));
    uploadClosers.forEach((btn) => btn.addEventListener("click", () => uploadDialog.close()));
    uploadDialog.addEventListener("click", (event) => {
      if (event.target === uploadDialog) uploadDialog.close();
    });
  }

  // -------------------------------------------------------------- dropzone
  const zone = document.getElementById("dropzone");
  const fileInput = document.getElementById("file-input");
  const dzTitle = document.getElementById("dz-title");
  const dzHint = document.getElementById("dz-hint");
  const uploadForm = document.getElementById("upload-form");
  const uploadSubmit = document.getElementById("upload-submit");

  const showFile = (file) => {
    if (!file || !dzTitle) return;
    const kb = file.size / 1024;
    dzTitle.textContent = file.name;
    dzHint.textContent = kb > 1024 ? `${(kb / 1024).toFixed(1)} MB` : `${Math.round(kb)} KB`;
    zone.classList.add("has-file");
  };

  if (zone && fileInput) {
    fileInput.addEventListener("change", () => showFile(fileInput.files[0]));

    ["dragenter", "dragover"].forEach((type) =>
      zone.addEventListener(type, (event) => {
        event.preventDefault();
        zone.classList.add("is-over");
      })
    );

    ["dragleave", "drop"].forEach((type) =>
      zone.addEventListener(type, (event) => {
        event.preventDefault();
        zone.classList.remove("is-over");
      })
    );

    zone.addEventListener("drop", (event) => {
      const files = event.dataTransfer && event.dataTransfer.files;
      if (files && files.length) {
        fileInput.files = files;
        showFile(files[0]);
      }
    });
  }

  if (uploadForm) {
    uploadForm.addEventListener("submit", () => {
      if (uploadSubmit) {
        uploadSubmit.disabled = true;
        uploadSubmit.textContent = "解析中…";
      }
    });
  }

  // -------------------------------------------------------- image export
  const exportDialog = document.getElementById("export-dialog");
  const exportOpeners = document.querySelectorAll("[data-open-export]");
  const exportClosers = document.querySelectorAll("[data-close-export]");
  const preview = document.getElementById("export-preview");
  const exportNote = document.getElementById("export-note");
  const btnSvg = document.getElementById("download-svg");
  const btnJpg = document.getElementById("download-jpg");

  let svgText = null;
  let svgSize = { w: 1600, h: 1200 };
  let currentMonth = "";
  let currentPerson = "";

  const setNote = (text) => {
    if (exportNote) exportNote.textContent = text || "";
  };

  const fileStem = () => {
    const parts = ["roster", currentMonth || "month"];
    if (currentPerson) parts.push(currentPerson.replace(/[\\/:*?"<>|]/g, "_"));
    return parts.join("-");
  };

  const loadPoster = async (month, person) => {
    if (!preview) return;
    currentMonth = month;
    currentPerson = person;
    preview.innerHTML = '<div class="export-loading">正在生成圖片…</div>';
    setNote("");
    [btnSvg, btnJpg].forEach((b) => b && (b.disabled = true));

    try {
      const query = new URLSearchParams({ m: month });
      if (person) query.set("person", person);
      const response = await fetch(`/export.svg?${query}`, { credentials: "same-origin" });
      if (!response.ok) throw new Error("generate failed");
      svgText = await response.text();
      preview.innerHTML = svgText;
      const node = preview.querySelector("svg");
      if (node) {
        svgSize = {
          w: parseFloat(node.getAttribute("width")) || node.viewBox.baseVal.width || 1600,
          h: parseFloat(node.getAttribute("height")) || node.viewBox.baseVal.height || 1200,
        };
      }
      setNote(`向量圖 ${Math.round(svgSize.w)} × ${Math.round(svgSize.h)} · 可在框內捲動預覽`);
    } catch (error) {
      preview.innerHTML = '<div class="export-loading">未能生成圖片，請稍後再試。</div>';
      svgText = null;
    } finally {
      [btnSvg, btnJpg].forEach((b) => b && (b.disabled = false));
    }
  };

  if (exportDialog) {
    exportOpeners.forEach((btn) =>
      btn.addEventListener("click", () => {
        openDialog(exportDialog);
        loadPoster(exportDialog.dataset.month || "", exportDialog.dataset.person || "");
      })
    );
    exportClosers.forEach((btn) => btn.addEventListener("click", () => exportDialog.close()));
    exportDialog.addEventListener("click", (event) => {
      if (event.target === exportDialog) exportDialog.close();
    });
  }

  const saveBlob = (blob, filename) => {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  };

  if (btnSvg) {
    btnSvg.addEventListener("click", () => {
      if (!svgText) return;
      saveBlob(new Blob([svgText], { type: "image/svg+xml;charset=utf-8" }), `${fileStem()}.svg`);
    });
  }

  if (btnJpg) {
    btnJpg.addEventListener("click", () => {
      if (!svgText) return;
      const label = btnJpg.textContent;
      btnJpg.disabled = true;
      btnJpg.textContent = "轉檔中…";

      const blob = new Blob([svgText], { type: "image/svg+xml;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const image = new Image();

      image.onload = () => {
        const scale = 2;
        const canvas = document.createElement("canvas");
        canvas.width = Math.round(svgSize.w * scale);
        canvas.height = Math.round(svgSize.h * scale);
        const ctx = canvas.getContext("2d");
        ctx.fillStyle = "#F6F3EE";
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
        canvas.toBlob((result) => {
          if (result) saveBlob(result, `${fileStem()}.jpg`);
          URL.revokeObjectURL(url);
          btnJpg.disabled = false;
          btnJpg.textContent = label;
        }, "image/jpeg", 0.95);
      };

      image.onerror = () => {
        URL.revokeObjectURL(url);
        setNote("JPG 轉檔失敗，可先下載 SVG。");
        btnJpg.disabled = false;
        btnJpg.textContent = label;
      };

      image.src = url;
    });
  }

  // -------------------------------------------------------- person filtering
  const filter = document.getElementById("person-filter");
  const rows = Array.from(document.querySelectorAll(".matrix tbody tr[data-name]"));
  const noMatch = document.querySelector(".no-match");

  if (filter && rows.length) {
    const apply = () => {
      const needle = filter.value.trim().toLowerCase();
      let visible = 0;
      rows.forEach((row) => {
        const hit = !needle || row.dataset.name.includes(needle);
        row.hidden = !hit;
        if (hit) visible += 1;
      });
      if (noMatch) noMatch.hidden = visible !== 0;
    };
    filter.addEventListener("input", apply);
    apply();
  }

  // ------------------------------------------------------- keyboard shortcut
  document.addEventListener("keydown", (event) => {
    if (event.key === "/" && filter && document.activeElement !== filter) {
      event.preventDefault();
      filter.focus();
    }
  });
})();
