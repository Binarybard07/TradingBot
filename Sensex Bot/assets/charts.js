// =============================================================================
// QUANT TERMINAL: CHART MANAGER (CORE VISUALIZATION)
// =============================================================================

window.QuantTerminal = window.QuantTerminal || {};

// Color hash lookup for options (constant mapping)
window.QuantTerminal.traceColors = {
    "-3_CE": "#a832a4", "-3_PE": "#e05de8",
    "-2_CE": "#ff00d4", "-2_PE": "#f582f0",
    "-1_CE": "#00ffd0", "-1_PE": "#ff5500",
    "0_CE":  "#00ff66", "0_PE":  "#ff003c",
    "1_CE":  "#00aaff", "1_PE":  "#ffaa00",
    "2_CE":  "#3252a8", "2_PE":  "#7fa2ff",
    "3_CE":  "#85a832", "3_PE":  "#cbf562",
};

// Line styles (0 = Solid, 1 = Dashed, 2 = Dotted)
window.QuantTerminal.traceLineStyles = {
    "-3_CE": 1, "-3_PE": 1,
    "-2_CE": 1, "-2_PE": 1,
    "-1_CE": 1, "-1_PE": 1,
    "0_CE":  0, "0_PE":  0,
    "1_CE":  2, "1_PE":  2,
    "2_CE":  2, "2_PE":  2,
    "3_CE":  2, "3_PE":  2,
};

// =============================================================================
// CHART MANAGER DEFINITION
// =============================================================================

window.QuantTerminal.ChartManager = {
    indexChart: null,
    optionsChart: null,
    layers: {},         // Keyed by Layer ID: { seriesObject, type, visible }
    priceMetric: 'mid_close',
    viewportSet: false,

    init: function() {
        const idxContainer = document.getElementById("index-chart-container");
        const optContainer = document.getElementById("options-chart-container");

        if (!idxContainer || !optContainer) return false;

        const chartOptions = {
            layout: {
                background: { type: 'solid', color: '#111111' },
                textColor: '#d1d4dc',
                fontSize: 11,
                fontFamily: 'monospace',
            },
            grid: {
                vertLines: { color: '#1e1e1e' },
                horzLines: { color: '#1e1e1e' },
            },
            rightPriceScale: {
                borderColor: '#2b2b2b',
                visible: true,
                autoScale: true,
                entireScaleMode: 0, // Normal scale mode
            },
            timeScale: {
                borderColor: '#2b2b2b',
                timeVisible: true,
                secondsVisible: true,
                rightOffset: 5,
                barSpacing: 6,
            },
            crosshair: {
                mode: 0,
                vertLine: { color: '#757575', width: 1, style: 3, labelBackgroundColor: '#2b2b2b' },
                horzLine: { color: '#757575', width: 1, style: 3, labelBackgroundColor: '#2b2b2b' },
            },
            handleScroll: { mouseWheel: true, pressedMouseMove: true },
            handleScale: { axisPressedMouseMove: true, mouseWheel: true, pinch: true },
        };

        // Create charts
        this.indexChart = LightweightCharts.createChart(idxContainer, { ...chartOptions, height: 350 });
        this.optionsChart = LightweightCharts.createChart(optContainer, { ...chartOptions, height: 450 });

        // Bind synchronization and hover handlers
        if (window.QuantTerminal.initSync) window.QuantTerminal.initSync();
        if (window.QuantTerminal.initHover) window.QuantTerminal.initHover();

        console.log("[ChartManager] Lightweight Charts initialized.");
        return true;
    },

    registerLayer: function(id, name, type, color, data) {
        // If layer already registered, just update data
        if (this.layers[id]) {
            this.layers[id].series.setData(data);
            return;
        }

        const chart = (type === "index") ? this.indexChart : this.optionsChart;
        if (!chart) return;

        // Parse distance/type key for styling
        let lineStyleVal = 0;
        let colorVal = color;
        if (type === "option") {
            const key = id.replace("opt_", "");
            colorVal = window.QuantTerminal.traceColors[key] || color;
            lineStyleVal = window.QuantTerminal.traceLineStyles[key] || 0;
        }

        const series = chart.addLineSeries({
            color: colorVal,
            lineWidth: type === "index" ? 2 : 1.5,
            lineStyle: lineStyleVal,
            title: name,
        });

        series.setData(data);

        this.layers[id] = {
            series: series,
            type: type,
            visible: true
        };
    },

    toggleLayer: function(id, visible) {
        const layer = this.layers[id];
        if (layer) {
            layer.series.applyOptions({ visible: visible });
            layer.visible = visible;
        }
    },

    removeLayer: function(id) {
        const layer = this.layers[id];
        if (layer) {
            const chart = (layer.type === "index") ? this.indexChart : this.optionsChart;
            chart.removeSeries(layer.series);
            delete this.layers[id];
        }
    },

    fitContent: function() {
        if (this.indexChart) this.indexChart.timeScale().fitContent();
        if (this.optionsChart) this.optionsChart.timeScale().fitContent();
    },

    reset: function() {
        // Remove all option layers
        Object.keys(this.layers).forEach(id => {
            if (id !== "index") this.removeLayer(id);
        });
        this.viewportSet = false;
    },

    resizeCharts: function() {
        // Re-read containers width and resize charts
        const idxContainer = document.getElementById("index-chart-container");
        const optContainer = document.getElementById("options-chart-container");
        if (!idxContainer || !optContainer) return;

        if (this.indexChart) {
            this.indexChart.resize(idxContainer.clientWidth, idxContainer.clientHeight || 350);
        }
        if (this.optionsChart) {
            this.optionsChart.resize(optContainer.clientWidth, optContainer.clientHeight || 450);
        }
    }
};

// =============================================================================
// DASH CLIENTSIDE CALLBACK INTERFACES
// =============================================================================

window.dash_clientside = window.dash_clientside || {};
window.dash_clientside.clientside = Object.assign(window.dash_clientside.clientside || {}, {
    
    initCharts: function(containerId) {
        window.QuantTerminal.ChartManager.init();
        return true;
    },

    updateCharts: function(chartDataStore) {
        if (!chartDataStore) return false;
        
        const mgr = window.QuantTerminal.ChartManager;
        const { layers, price_metric, loaded_range, window_span } = chartDataStore;
        
        mgr.priceMetric = price_metric || 'mid_close';
        window.QuantTerminal.loadedRange = loaded_range;

        // Register/update all incoming data layers
        layers.forEach(layer => {
            mgr.registerLayer(layer.id, layer.name, layer.type, layer.color, layer.data);
        });

        // Set initial viewport range or center on pending jump
        if (layers.length > 0 && layers[0].data.length > 0) {
            const timeScale = mgr.indexChart.timeScale();
            
            if (window.QuantTerminal.pendingJumpEpoch !== null) {
                const epochSec = window.QuantTerminal.pendingJumpEpoch;
                const visibleRange = timeScale.getVisibleRange();
                const span = visibleRange ? (visibleRange.to - visibleRange.from) : window_span;
                const half = Math.floor(span / 2);
                
                timeScale.setVisibleRange({
                    from: epochSec - half,
                    to: epochSec + half
                });
                window.QuantTerminal.pendingJumpEpoch = null;
                mgr.viewportSet = true;
            } else if (!mgr.viewportSet) {
                const start = layers[0].data[0].time;
                const end = start + window_span;
                timeScale.setVisibleRange({ from: start, to: end });
                mgr.viewportSet = true;
            }
        }
        return true;
    },

    updateLayerVisibility: function(activeList) {
        const mgr = window.QuantTerminal.ChartManager;
        if (!mgr.layers) return false;

        // Loop registered layers and hide/show them based on Checklist selection
        Object.keys(mgr.layers).forEach(layerId => {
            // Index checkbox matches layer 'index'
            // Option checkbox matches layer 'opt_-1_CE'
            const checkKey = layerId.replace("opt_", "");
            const isVisible = activeList.includes(checkKey);
            mgr.toggleLayer(layerId, isVisible);
        });
        return true;
    },

    // Collapsible sidebars resizing setup
    initLayoutResizers: function(id) {
        const btnLeft = document.getElementById("collapse-left-sidebar");
        const btnRight = document.getElementById("collapse-right-sidebar");

        if (btnLeft && !btnLeft.onclick) {
            btnLeft.onclick = () => {
                const sidebar = document.getElementById("left-sidebar-panel");
                if (sidebar.style.width === "0px") {
                    sidebar.style.width = "220px";
                    sidebar.style.minWidth = "220px";
                    sidebar.style.padding = "12px";
                    btnLeft.innerText = "◀ COLLAPSE";
                } else {
                    sidebar.style.width = "0px";
                    sidebar.style.minWidth = "0px";
                    sidebar.style.padding = "0px";
                    sidebar.style.overflow = "hidden";
                    btnLeft.innerText = "EXPAND ▶";
                }
                setTimeout(() => window.QuantTerminal.ChartManager.resizeCharts(), 250);
            };
        }

        if (btnRight && !btnRight.onclick) {
            btnRight.onclick = () => {
                const sidebar = document.getElementById("right-sidebar-panel");
                if (sidebar.style.width === "0px") {
                    sidebar.style.width = "280px";
                    sidebar.style.minWidth = "280px";
                    sidebar.style.padding = "12px";
                    btnRight.innerText = "COLLAPSE SNAPSHOT ▶";
                } else {
                    sidebar.style.width = "0px";
                    sidebar.style.minWidth = "0px";
                    sidebar.style.padding = "0px";
                    sidebar.style.overflow = "hidden";
                    btnRight.innerText = "◀ SNAPSHOT";
                }
                setTimeout(() => window.QuantTerminal.ChartManager.resizeCharts(), 250);
            };
        }

        // Window resize layout resize observer
        window.addEventListener("resize", () => {
            window.QuantTerminal.ChartManager.resizeCharts();
        });

        return true;
    }
});
