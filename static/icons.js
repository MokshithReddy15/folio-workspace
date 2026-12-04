(function (global) {
  "use strict";

  const ICON_PATHS = {
    logo: '<rect x="3.5" y="3.5" width="17" height="17" rx="4"/><path d="M8.5 7.5v9M8.5 12l5.5-4.5M8.5 12l5.5 4.5"/><circle cx="15.5" cy="7.5" r="1.1" fill="currentColor" stroke="none"/><circle cx="15.5" cy="16.5" r="1.1" fill="currentColor" stroke="none"/>',
    chat: '<path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>',
    sources: '<path d="M4 6h16M4 12h16M4 18h10"/><circle cx="18" cy="18" r="2"/>',
    graph: '<circle cx="12" cy="5" r="2.5"/><circle cx="5.5" cy="18" r="2.5"/><circle cx="18.5" cy="18" r="2.5"/><path d="M10.5 7.2L6.8 15.6M13.5 7.2l3.7 8.4M8 18h8"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    trash: '<path d="M3 6h18M8 6V4a1 1 0 0 1 1-1h6a1 1 0 0 1 1 1v2m2 0v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2V6h12zM10 11v6M14 11v6"/>',
    send: '<path d="M22 2L11 13M22 2l-7 20-4-9-9-4 20-7z"/>',
    sparkles: '<path d="M12 3l1.9 4.6L18.5 9.5l-4.6 1.9L12 16l-1.9-4.6L5.5 9.5l4.6-1.9L12 3zM19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15z"/>',
    cpu: '<rect x="5" y="5" width="14" height="14" rx="2"/><rect x="9" y="9" width="6" height="6" rx="1"/><path d="M9 2v3M15 2v3M9 19v3M15 19v3M2 9h3M2 15h3M19 9h3M19 15h3"/>',
    cloud: '<path d="M17.5 19H7a4.5 4.5 0 0 1-.4-9A5.5 5.5 0 0 1 17.3 8.5 4 4 0 0 1 17.5 19z"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35"/>',
    upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
    folder: '<path d="M3 6a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z"/>',
    file: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6M8 13h8M8 17h5"/>',
    book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/>',
    unit: '<path d="M12 2L3 6.5 12 11l9-4.5L12 2z"/><path d="M3 12l9 4.5 9-4.5M3 17.5L12 22l9-4.5"/>',
    ppt: '<rect x="3" y="4" width="18" height="12" rx="2"/><path d="M12 16v4M8 20h8M8 9h4M8 12h8"/>',
    practice: '<path d="M9 11l3 3L22 4"/><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11"/>',
    pyq: '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M9.5 13.5a2.2 2.2 0 0 1 4.2.9c0 1.4-1.7 1.9-1.7 2.8m0 2.3h.01"/>',
    pending: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    copy: '<rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
    check: '<path d="M20 6L9 17l-5-5"/>',
    close: '<path d="M18 6L6 18M6 6l12 12"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M4.93 19.07l1.41-1.41M17.66 6.34l1.41-1.41"/>',
    moon: '<path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/>',
    split: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M12 4v16"/>',
    maximize: '<path d="M15 3h6v6M9 21H3v-6M21 3l-7 7M3 21l7-7"/>',
    minimize: '<path d="M4 14h6v6M20 10h-6V4M14 10l7-7M10 14l-7 7"/>',
    refresh: '<path d="M21 12a9 9 0 1 1-2.64-6.36"/><path d="M21 3v6h-6"/>',
    alert: '<path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><path d="M12 9v4M12 17h.01"/>',
    "chevron-down": '<path d="M6 9l6 6 6-6"/>',
    "zoom-in": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35M11 8v6M8 11h6"/>',
    "zoom-out": '<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.35-4.35M8 11h6"/>',
    fit: '<path d="M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3"/>',
    scope: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="2.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    eye: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>',
    sidebar: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    study: '<path d="M22 10l-10-5-10 5 10 5 10-5z"/><path d="M6 12v5c0 1.66 2.69 3 6 3s6-1.34 6-3v-5"/>',
    shuffle: '<path d="M16 3h5v5M4 20L21 3M21 16v5h-5M15 15l6 6M4 4l5 5"/>'
  };

  function cleanClass(value) {
    return String(value || "").replace(/[^a-zA-Z0-9_\- ]/g, "").trim();
  }

  function svg(name, className) {
    const key = String(name || "file").toLowerCase().trim();
    const body = ICON_PATHS[key] || ICON_PATHS.file;
    const extra = cleanClass(className);
    const cls = extra ? `folio-icon folio-icon-${cleanClass(key)} ${extra}` : `folio-icon folio-icon-${cleanClass(key)}`;
    return (
      `<svg class="${cls}" viewBox="0 0 24 24" width="16" height="16" ` +
      `fill="none" stroke="currentColor" stroke-width="1.75" ` +
      `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`
    );
  }

  function normalizeType(value) {
    return String(value || "")
      .toLowerCase()
      .trim()
      .replace(/[\s-]+/g, "_");
  }

  function nodeIcon(nodeType) {
    const t = normalizeType(nodeType);
    if (t === "course_handout" || t === "handout" || t === "course" || t === "syllabus") {
      return svg("book");
    }
    if (t === "unit" || t === "unit_node") {
      return svg("unit");
    }
    if (t === "unit_ppt" || t === "ppt" || t === "pptx" || t === "slides" || t === "lecture") {
      return svg("ppt");
    }
    if (t === "practice_set" || t === "practice_question" || t === "practice" || t === "tutorial") {
      return svg("practice");
    }
    if (t === "pyq_paper" || t === "pyq_question" || t === "specific_pyq_question" || t === "pyq" || t === "exam") {
      return svg("pyq");
    }
    if (t === "pending_syllabus" || t === "pending") {
      return svg("pending");
    }
    return svg("file");
  }

  function docIcon(docType) {
    const t = normalizeType(docType);
    if (t === "course_handout" || t === "handout" || t === "syllabus" || t === "textbook" || t === "book") {
      return svg("book");
    }
    if (t === "unit_ppt" || t === "ppt" || t === "pptx" || t === "slides" || t === "lecture_slides") {
      return svg("ppt");
    }
    if (t === "practice_set" || t === "practice" || t === "assignment" || t === "worksheet") {
      return svg("practice");
    }
    if (t === "pyq_paper" || t === "pyq" || t === "question_paper" || t === "exam") {
      return svg("pyq");
    }
    if (t === "pending_syllabus" || t === "pending") {
      return svg("pending");
    }
    if (t === "unit") {
      return svg("unit");
    }
    return svg("file");
  }

  global.FolioIcons = {
    svg: svg,
    nodeIcon: nodeIcon,
    docIcon: docIcon,
    names: Object.keys(ICON_PATHS)
  };
})(window);
