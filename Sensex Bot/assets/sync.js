// =============================================================================
// QUANT TERMINAL: SYNCHRONIZATION MODULE
// =============================================================================

window.QuantTerminal = window.QuantTerminal || {};

window.QuantTerminal.isLoadingMore = false;

window.QuantTerminal.initSync = function() {
    const indexChart = window.QuantTerminal.indexChart;
    const optionsChart = window.QuantTerminal.optionsChart;

    if (!indexChart || !optionsChart) return;

    let isSyncingRange = false;

    const timeScaleIdx = indexChart.timeScale();
    const timeScaleOpt = optionsChart.timeScale();

    // 1. Zoom and Pan Synchronization
    timeScaleIdx.subscribeVisibleLogicalRangeChange((range) => {
        if (isSyncingRange || !range) return;
        isSyncingRange = true;
        timeScaleOpt.setVisibleLogicalRange(range);
        isSyncingRange = false;
        
        window.QuantTerminal.checkWindowLoading();
    });

    timeScaleOpt.subscribeVisibleLogicalRangeChange((range) => {
        if (isSyncingRange || !range) return;
        isSyncingRange = true;
        timeScaleIdx.setVisibleLogicalRange(range);
        isSyncingRange = false;
        
        window.QuantTerminal.checkWindowLoading();
    });

    // 2. Crosshair Synchronisation
    let isSyncingCrosshair = false;

    indexChart.subscribeCrosshairMove((param) => {
        if (isSyncingCrosshair || !param.point) return;
        isSyncingCrosshair = true;
        optionsChart.setCrosshairPosition(param.point, param.time);
        isSyncingCrosshair = false;
    });

    optionsChart.subscribeCrosshairMove((param) => {
        if (isSyncingCrosshair || !param.point) return;
        isSyncingCrosshair = true;
        indexChart.setCrosshairPosition(param.point, param.time);
        isSyncingCrosshair = false;
    });
};

// =============================================================================
// WINDOWED LOADING TRIGGER
// =============================================================================

window.QuantTerminal.checkWindowLoading = function() {
    if (!window.QuantTerminal.indexChart) return;

    const timeScale = window.QuantTerminal.indexChart.timeScale();
    const visibleRange = timeScale.getVisibleRange();
    if (!visibleRange || !visibleRange.from || !visibleRange.to) return;

    const [loadedStart, loadedEnd] = window.QuantTerminal.loadedRange;
    if (loadedStart === null || loadedEnd === null) return;

    // Buffer threshold: 120 seconds (2 minutes)
    const buffer = 120;
    let newStart = loadedStart;
    let newEnd = loadedEnd;
    let needsUpdate = false;

    if (visibleRange.from < loadedStart + buffer) {
        // Extend backwards by 15 minutes
        newStart = loadedStart - 900;
        needsUpdate = true;
    }

    if (visibleRange.to > loadedEnd - buffer) {
        // Extend forwards by 15 minutes
        newEnd = loadedEnd + 900;
        needsUpdate = true;
    }

    if (needsUpdate && !window.QuantTerminal.isLoadingMore) {
        window.QuantTerminal.isLoadingMore = true;
        console.log(`[QuantTerminal] Boundary reached. Requesting extended window: [${newStart}, ${newEnd}]`);
        
        const trigger = document.getElementById("requested-range-trigger");
        if (trigger) {
            trigger.value = JSON.stringify([newStart, newEnd]);
            trigger.dispatchEvent(new Event('input', { bubbles: true }));
        }
    }
};
