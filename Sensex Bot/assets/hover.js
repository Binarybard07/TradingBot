// =============================================================================
// QUANT TERMINAL: HOVERSnap & STATE HIGHLIGHTING MODULE
// =============================================================================

window.QuantTerminal = window.QuantTerminal || {};

window.QuantTerminal.hoverLookup = {};
window.QuantTerminal.prevSnapshot = {}; // Caches values from last hover event

window.QuantTerminal.traceColors = {
    "-3_CE": "#a832a4", "-3_PE": "#e05de8",
    "-2_CE": "#ff00d4", "-2_PE": "#f582f0",
    "-1_CE": "#00ffd0", "-1_PE": "#ff5500",
    "0_CE":  "#00ff66", "0_PE":  "#ff003c",
    "1_CE":  "#00aaff", "1_PE":  "#ffaa00",
    "2_CE":  "#3252a8", "2_PE":  "#7fa2ff",
    "3_CE":  "#85a832", "3_PE":  "#cbf562",
};

window.QuantTerminal.initHover = function() {
    const indexChart = window.QuantTerminal.ChartManager.indexChart;
    const optionsChart = window.QuantTerminal.ChartManager.optionsChart;

    if (!indexChart || !optionsChart) return;

    indexChart.subscribeCrosshairMove((param) => {
        window.QuantTerminal.updateHoverPanel(param);
    });
    optionsChart.subscribeCrosshairMove((param) => {
        window.QuantTerminal.updateHoverPanel(param);
    });
};

// =============================================================================
// SNAPSHOT COMPACT CARD GENERATOR WITH CHANGE DETECTION
// =============================================================================

window.QuantTerminal.updateHoverPanel = function(param) {
    const panel = document.getElementById("hover-details-panel");
    if (!panel) return;

    if (!param || !param.time) {
        panel.innerHTML = "";
        const placeholder = document.createElement("div");
        placeholder.innerText = "Hover over the charts to view the 6-contract market snapshot.";
        placeholder.style.color = "#666";
        placeholder.style.fontStyle = "italic";
        placeholder.style.fontSize = "12px";
        panel.appendChild(placeholder);
        return;
    }

    const timeKey = param.time;
    const state = window.QuantTerminal.hoverLookup[timeKey];

    if (!state) return;

    panel.innerHTML = "";

    // 1. Snapshot Header Card
    const headerCard = document.createElement("div");
    headerCard.style.padding = "10px";
    headerCard.style.backgroundColor = "#222";
    headerCard.style.border = "1px solid #333";
    headerCard.style.borderRadius = "3px";
    headerCard.style.marginBottom = "12px";
    headerCard.style.fontSize = "12px";
    headerCard.style.lineHeight = "1.4";

    headerCard.innerHTML = `
        <div><span style="color: #666">Time:</span> ${state.timestamp_str}</div>
        <div><span style="color: #666">Index:</span> <b style="color: #fff">${state.index_ltp ? state.index_ltp.toFixed(2) : "NULL"}</b></div>
        <div><span style="color: #666">ATM:</span> <b style="color: #00ff66">${state.atm_snapshot || "NULL"}</b></div>
    `;
    panel.appendChild(headerCard);

    // 2. Build Compact Side-by-Side / Grid Cards for the 6 Active Contracts
    const sorted = [...state.contracts].sort((a, b) => {
        const distA = a.distance_steps !== null ? a.distance_steps : 999;
        const distB = b.distance_steps !== null ? b.distance_steps : 999;
        if (distA !== distB) return distA - distB;
        return (a.option_type === "PE" ? 1 : 0) - (b.option_type === "PE" ? 1 : 0);
    });

    const metric = window.QuantTerminal.ChartManager.priceMetric;

    sorted.forEach(contract => {
        const dist = contract.distance_steps;
        const optType = contract.option_type;
        if (dist === null || !optType) return;

        const traceKey = `${dist}_${optType}`;
        const color = window.QuantTerminal.traceColors[traceKey] || "#888";
        const distLabel = dist === 0 ? "ATM" : `ATM${dist > 0 ? '+' : ''}${dist}`;

        // Get previous cached state for this contract to detect changes
        const prev = window.QuantTerminal.prevSnapshot[traceKey] || {};

        // Extract values
        const price = contract[metric];
        const spread = contract.spread_avg;
        const bid = contract.best_bid;
        const ask = contract.best_ask;
        const bidQty = contract.best_bid_qty;
        const askQty = contract.best_ask_qty;
        const ticks = contract.tick_count;

        // Perform change detection & highlighting
        let priceStyle = "color: #bbb;";
        if (prev.price !== undefined && price !== null) {
            if (price > prev.price) priceStyle = "color: #00ff66; font-weight: bold; background-color: rgba(0,255,102,0.1);";
            else if (price < prev.price) priceStyle = "color: #ff003c; font-weight: bold; background-color: rgba(255,0,60,0.1);";
        }

        let spreadStyle = "color: #bbb;";
        if (prev.spread !== undefined && spread !== null && spread > prev.spread) {
            spreadStyle = "color: #ffaa00; background-color: rgba(255,170,0,0.15); padding: 0 2px;"; // Widened spread alert
        }

        let ticksStyle = "color: #bbb;";
        if (prev.ticks !== undefined && ticks !== null && ticks > prev.ticks) {
            ticksStyle = "color: #00aaff; font-weight: bold;"; // Tick increase flash
        }

        // Cache current values for the next hover cycle
        window.QuantTerminal.prevSnapshot[traceKey] = { price, spread, ticks };

        // Construct Card using DOM Elements
        const card = document.createElement("div");
        card.style.backgroundColor = "#161616";
        card.style.borderLeft = `3px solid ${color}`;
        card.style.borderRadius = "2px";
        card.style.padding = "6px 10px";
        card.style.marginBottom = "8px";
        card.style.fontSize = "11px";

        // Header Title
        const header = document.createElement("div");
        header.style.display = "flex";
        header.style.justifyContent = "space-between";
        header.style.borderBottom = "1px solid #222";
        header.style.paddingBottom = "3px";
        header.style.marginBottom = "4px";
        header.innerHTML = `
            <span style="color: ${color}; font-weight: bold">${distLabel} ${optType}</span>
            <span style="color: #555; font-size: 9px">${contract.strike}</span>
        `;
        card.appendChild(header);

        if (contract.contract_symbol === null) {
            const nullDiv = document.createElement("div");
            nullDiv.innerText = "NULL";
            nullDiv.style.color = "#444";
            card.appendChild(nullDiv);
            panel.appendChild(card);
            return;
        }

        // Metrics Grid (2 columns layout)
        const grid = document.createElement("div");
        grid.style.display = "grid";
        grid.style.gridTemplateColumns = "1fr 1fr";
        grid.style.gap = "4px";

        // Col 1: Price & Spread
        const col1 = document.createElement("div");
        col1.innerHTML = `
            <div><span style="color: #555">Price :</span> <span style="${priceStyle}">${price ? price.toFixed(2) : "NULL"}</span></div>
            <div><span style="color: #555">Spread:</span> <span style="${spreadStyle}">${spread ? spread.toFixed(2) : "NULL"}</span></div>
            <div><span style="color: #555">Ticks :</span> <span style="${ticksStyle}">${ticks || 0}</span></div>
        `;
        grid.appendChild(col1);

        // Col 2: Bid/Ask & Quantities
        const col2 = document.createElement("div");
        col2.innerHTML = `
            <div><span style="color: #555">Bid:</span> ${bid ? bid.toFixed(2) : "NULL"} <span style="color: #777">(${bidQty || 0})</span></div>
            <div><span style="color: #555">Ask:</span> ${ask ? ask.toFixed(2) : "NULL"} <span style="color: #777">(${askQty || 0})</span></div>
        `;
        grid.appendChild(col2);

        card.appendChild(grid);
        panel.appendChild(card);
    });
};

// =============================================================================
// CLIENTSIDE CALLBACK INTERFACES
// =============================================================================

window.dash_clientside = window.dash_clientside || {};
window.dash_clientside.clientside = Object.assign(window.dash_clientside.clientside || {}, {
    
    updateHoverLookup: function(hoverLookupStore) {
        if (!hoverLookupStore) return false;
        
        Object.assign(window.QuantTerminal.hoverLookup, hoverLookupStore);
        window.QuantTerminal.isLoadingMore = false;
        return true;
    }
});
