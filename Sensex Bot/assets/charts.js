// =============================================================================
// QUANT TERMINAL: CHARTS MODULE
// =============================================================================

window.QuantTerminal = window.QuantTerminal || {};

window.QuantTerminal.priceMetric = 'mid_close';
window.QuantTerminal.loadedRange = [null, null]; // Unix timestamps [min, max]
window.QuantTerminal.chartsInitialized = false;

// Trace styles config matching Python definitions
window.QuantTerminal.traceStyles = {
    "-1_CE": { name: "ATM-100 CE", color: "#00ffd0", lineStyle: 1 }, // Dashed
    "-1_PE": { name: "ATM-100 PE", color: "#ff5500", lineStyle: 1 }, // Dashed
    "0_CE":  { name: "ATM CE",     color: "#00ff66", lineStyle: 0 }, // Solid
    "0_PE":  { name: "ATM PE",     color: "#ff003c", lineStyle: 0 }, // Solid
    "1_CE":  { name: "ATM+100 CE", color: "#00aaff", lineStyle: 2 }, // Dotted
    "1_PE":  { name: "ATM+100 PE", color: "#ffaa00", lineStyle: 2 }, // Dotted
};

// =============================================================================
// CHART CREATION & INITIALIZATION
// =============================================================================

window.QuantTerminal.initCharts = function() {
    const idxContainer = document.getElementById("index-chart-container");
    const optContainer = document.getElementById("options-chart-container");

    if (!idxContainer || !optContainer) {
        console.warn("[QuantTerminal] Chart containers not found in DOM yet.");
        return false;
    }

    // Common TradingView chart options
    const chartOptions = {
        layout: {
            background: { type: 'solid', color: '#111111' },
            textColor: '#d1d4dc',
            fontSize: 12,
            fontFamily: 'monospace',
        },
        grid: {
            vertLines: { color: '#1e1e1e' },
            horzLines: { color: '#1e1e1e' },
        },
        rightPriceScale: {
            borderColor: '#2b2b2b',
            visible: true,
        },
        timeScale: {
            borderColor: '#2b2b2b',
            timeVisible: true,
            secondsVisible: true,
        },
        crosshair: {
            mode: 0, // Normal crosshair
            vertLine: {
                color: '#757575',
                width: 1,
                style: 3, // Dotted line
                labelBackgroundColor: '#2b2b2b',
            },
            horzLine: {
                color: '#757575',
                width: 1,
                style: 3,
                labelBackgroundColor: '#2b2b2b',
            },
        },
        handleScroll: {
            mouseWheel: true,
            pressedMouseMove: true,
        },
        handleScale: {
            axisPressedMouseMove: true,
            mouseWheel: true,
            pinch: true,
        },
    };

    // 1. Create Index Chart
    const indexChart = LightweightCharts.createChart(idxContainer, {
        ...chartOptions,
        height: 320,
    });
    const indexSeries = indexChart.addLineSeries({
        color: '#ffffff',
        lineWidth: 2,
        title: 'INDEX',
    });

    // 2. Create Options Chart
    const optionsChart = LightweightCharts.createChart(optContainer, {
        ...chartOptions,
        height: 480,
    });

    // Create the 6 active option series
    const optionSeriesMap = {};
    Object.entries(window.QuantTerminal.traceStyles).forEach(([key, style]) => {
        optionSeriesMap[key] = optionsChart.addLineSeries({
            color: style.color,
            lineWidth: 1.5,
            lineStyle: style.lineStyle,
            title: style.name,
        });
    });

    // Store references in global state
    window.QuantTerminal.indexChart = indexChart;
    window.QuantTerminal.optionsChart = optionsChart;
    window.QuantTerminal.indexSeries = indexSeries;
    window.QuantTerminal.optionsSeries = optionSeriesMap;
    window.QuantTerminal.chartsInitialized = true;

    // Trigger crosshair and range sync hooks
    if (window.QuantTerminal.initSync) {
        window.QuantTerminal.initSync();
    }
    if (window.QuantTerminal.initHover) {
        window.QuantTerminal.initHover();
    }

    console.log("[QuantTerminal] TV Lightweight Charts initialized successfully.");
    return true;
};

// =============================================================================
// DATA LOAD & UPDATE
// =============================================================================

window.QuantTerminal.updateChartsData = function(data) {
    if (!window.QuantTerminal.chartsInitialized) {
        if (!window.QuantTerminal.initCharts()) return;
    }

    const { index, options, price_metric, loaded_range } = data;
    window.QuantTerminal.priceMetric = price_metric || 'mid_close';
    window.QuantTerminal.loadedRange = loaded_range;

    // Set Index data
    if (index) {
        window.QuantTerminal.indexSeries.setData(index);
    }

    // Set Options data
    if (options) {
        // Group input option rows by key (e.g. "-1_CE", "0_PE")
        const grouped = {};
        Object.keys(window.QuantTerminal.traceStyles).forEach(key => {
            grouped[key] = [];
        });

        options.forEach(row => {
            const key = `${row.distance_steps}_${row.option_type}`;
            if (grouped[key]) {
                grouped[key].push({
                    time: row.time,
                    value: row.value
                });
            }
        });

        // Push data to respective series
        Object.entries(grouped).forEach(([key, seriesData]) => {
            if (window.QuantTerminal.optionsSeries[key]) {
                window.QuantTerminal.optionsSeries[key].setData(seriesData);
            }
        });
    }

    // Set initial visible window range (only on first load)
    if (index && index.length > 0 && !window.QuantTerminal.viewportSet) {
        const start = index[0].time;
        // Default visible range to first 15 minutes (900 seconds)
        const end = Math.min(start + 900, index[index.length - 1].time);
        
        window.QuantTerminal.indexChart.timeScale().setVisibleRange({
            from: start,
            to: end
        });
        window.QuantTerminal.viewportSet = true;
    }
};

// =============================================================================
// DASH CLIENTSIDE CALLBACK INTERFACES
// =============================================================================

window.dash_clientside = window.dash_clientside || {};
window.dash_clientside.clientside = Object.assign(window.dash_clientside.clientside || {}, {
    
    // Callback to initialize charts on first layout render
    initCharts: function(containerId) {
        window.QuantTerminal.initCharts();
        return true;
    },

    // Callback to update charts when the requested data window updates
    updateCharts: function(chartDataStore) {
        if (!chartDataStore) return false;
        window.QuantTerminal.updateChartsData(chartDataStore);
        return true;
    }
});
