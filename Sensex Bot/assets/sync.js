// =============================================================================
// QUANT TERMINAL: SYNCHRONIZATION & EVENT NAVIGATION MODULE
// =============================================================================

window.QuantTerminal = window.QuantTerminal || {};

window.QuantTerminal.isLoadingMore = false;
window.QuantTerminal.pendingJumpEpoch = null;

window.QuantTerminal.initSync = function() {
    const indexChart = window.QuantTerminal.ChartManager.indexChart;
    const optionsChart = window.QuantTerminal.ChartManager.optionsChart;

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
    const mgr = window.QuantTerminal.ChartManager;
    if (!mgr.indexChart) return;

    const timeScale = mgr.indexChart.timeScale();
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
        newStart = loadedStart - 900;
        needsUpdate = true;
    }

    if (visibleRange.to > loadedEnd - buffer) {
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

// =============================================================================
// DASH CLIENTSIDE CALLBACK INTERFACES
// =============================================================================

window.dash_clientside = window.dash_clientside || {};
window.dash_clientside.clientside = Object.assign(window.dash_clientside.clientside || {}, {
    
    // Jump to specific timestamp and center viewport
    jumpToTime: function(jumpTimestamp) {
        if (!jumpTimestamp) return false;
        const epochSec = parseInt(jumpTimestamp);
        
        const [loadedStart, loadedEnd] = window.QuantTerminal.loadedRange;
        const mgr = window.QuantTerminal.ChartManager;
        if (!mgr.indexChart) return false;

        const timeScale = mgr.indexChart.timeScale();
        const visibleRange = timeScale.getVisibleRange();
        const span = visibleRange ? (visibleRange.to - visibleRange.from) : 900;
        const half = Math.floor(span / 2);

        // Check if jump target falls outside currently loaded memory segment
        if (loadedStart === null || loadedEnd === null || epochSec < loadedStart || epochSec > loadedEnd) {
            console.log(`[QuantTerminal] Jump target ${epochSec} outside cache. Requesting range...`);
            
            const newStart = epochSec - 900;
            const newEnd = epochSec + 900;
            
            window.QuantTerminal.isLoadingMore = true;
            window.QuantTerminal.pendingJumpEpoch = epochSec;

            // Trigger Python callback
            const trigger = document.getElementById("requested-range-trigger");
            if (trigger) {
                trigger.value = JSON.stringify([newStart, newEnd]);
                trigger.dispatchEvent(new Event('input', { bubbles: true }));
            }
        } else {
            // Target is already loaded. Shift viewport immediately.
            timeScale.setVisibleRange({
                from: epochSec - half,
                to: epochSec + half
            });
        }
        return true;
    }
});
