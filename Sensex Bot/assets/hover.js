// =============================================================================
// QUANT TERMINAL: HOVERSnap MODULE
// =============================================================================

window.QuantTerminal = window.QuantTerminal || {};

window.QuantTerminal.hoverLookup = {};

window.QuantTerminal.traceColors = {
    "-1_CE": "#00ffd0",
    "-1_PE": "#ff5500",
    "0_CE":  "#00ff66",
    "0_PE":  "#ff003c",
    "1_CE":  "#00aaff",
    "1_PE":  "#ffaa00",
};

window.QuantTerminal.initHover = function() {
    const indexChart = window.QuantTerminal.indexChart;
    const optionsChart = window.QuantTerminal.optionsChart;

    if (!indexChart || !optionsChart) return;

    // Listen to crosshair moves on both charts to update the hover panel
    indexChart.subscribeCrosshairMove((param) => {
        window.QuantTerminal.updateHoverPanel(param);
    });

    optionsChart.subscribeCrosshairMove((param) => {
        window.QuantTerminal.updateHoverPanel(param);
    });
};

// =============================================================================
// DOM RENDERING FOR HOVER SNAPSHOT (STRUCTURED DOM CREATION)
// =============================================================================

window.QuantTerminal.updateHoverPanel = function(param) {
    const panel = document.getElementById("hover-details-panel");
    if (!panel) return;

    if (!param || !param.time) {
        // Clear panel or show default prompt
        panel.innerHTML = "";
        const placeholder = document.createElement("div");
        placeholder.innerText = "Hover over the charts to view the 6-contract market snapshot.";
        placeholder.style.color = "#666";
        placeholder.style.fontStyle = "italic";
        placeholder.style.fontSize = "13px";
        panel.appendChild(placeholder);
        return;
    }

    const timeKey = param.time; // Unix seconds
    const state = window.QuantTerminal.hoverLookup[timeKey];

    if (!state) {
        panel.innerHTML = "";
        const noData = document.createElement("div");
        noData.innerText = `No lookup data for time: ${timeKey}`;
        noData.style.color = "#ff003c";
        panel.appendChild(noData);
        return;
    }

    // Clear previous panel content
    panel.innerHTML = "";

    // 1. Build Header Card (Timestamp, Index LTP, ATM Snapshot)
    const headerCard = document.createElement("div");
    headerCard.style.padding = "12px";
    headerCard.style.backgroundColor = "#222";
    headerCard.style.border = "1px solid #333";
    headerCard.style.borderRadius = "4px";
    headerCard.style.marginBottom = "16px";
    headerCard.style.fontFamily = "monospace";
    headerCard.style.fontSize = "13px";
    headerCard.style.lineHeight = "1.5";

    const tsDiv = document.createElement("div");
    tsDiv.innerHTML = `<span style="color: #888">Timestamp: </span> ${state.timestamp_str}`;
    headerCard.appendChild(tsDiv);

    const ltpDiv = document.createElement("div");
    const ltpVal = state.index_ltp !== null ? state.index_ltp.toFixed(2) : "NULL";
    ltpDiv.innerHTML = `<span style="color: #888">Index LTP: </span> <b style="color: #fff">${ltpVal}</b>`;
    headerCard.appendChild(ltpDiv);

    const atmDiv = document.createElement("div");
    const atmVal = state.atm_snapshot !== null ? state.atm_snapshot : "NULL";
    atmDiv.innerHTML = `<span style="color: #888">ATM Snap:  </span> <b style="color: #00ff66">${atmVal}</b>`;
    headerCard.appendChild(atmDiv);

    panel.appendChild(headerCard);

    // 2. Render each of the 6 active contracts
    // Sort logic matching standard layout: distance steps ascending (-1, 0, 1) and CE -> PE
    const sortedContracts = [...state.contracts].sort((a, b) => {
        const distA = a.distance_steps !== null ? a.distance_steps : 999;
        const distB = b.distance_steps !== null ? b.distance_steps : 999;
        if (distA !== distB) return distA - distB;
        return (a.option_type === "PE" ? 1 : 0) - (b.option_type === "PE" ? 1 : 0);
    });

    sortedContracts.forEach(contract => {
        const dist = contract.distance_steps;
        const optType = contract.option_type;
        const distLabel = dist !== null ? (dist === 0 ? "ATM" : `ATM${dist > 0 ? '+' : ''}${dist}`) : "NULL";
        const traceKey = `${dist}_${optType}`;
        const color = window.QuantTerminal.traceColors[traceKey] || "#888";

        const card = document.createElement("div");
        card.style.padding = "12px 0";
        card.style.borderBottom = "1px solid #222";
        card.style.fontSize = "12px";
        card.style.fontFamily = "monospace";

        const titleDiv = document.createElement("div");
        titleDiv.style.display = "flex";
        titleDiv.style.justifyContent = "space-between";
        titleDiv.style.marginBottom = "6px";
        titleDiv.innerHTML = `<span style="color: ${color}; font-weight: bold; font-size: 13px">${distLabel} ${optType}</span>`;
        card.appendChild(titleDiv);

        if (contract.contract_symbol === null) {
            const nullDiv = document.createElement("div");
            nullDiv.innerText = "No active contract (NULL)";
            nullDiv.style.color = "#555";
            nullDiv.style.fontStyle = "italic";
            card.appendChild(nullDiv);
            panel.appendChild(card);
            return;
        }

        const symDiv = document.createElement("div");
        symDiv.innerText = contract.contract_symbol;
        symDiv.style.color = "#888";
        symDiv.style.fontSize = "10px";
        symDiv.style.marginBottom = "6px";
        symDiv.style.wordBreak = "break-all";
        card.appendChild(symDiv);

        // Structured metrics list
        const metrics = [
            ["Strike", contract.strike !== null ? contract.strike.toString() : "NULL"],
            ["Expiry", contract.expiry || "NULL"],
            ["Mid Open", contract.mid_open !== null ? contract.mid_open.toFixed(2) : "NULL"],
            ["Mid High", contract.mid_high !== null ? contract.mid_high.toFixed(2) : "NULL"],
            ["Mid Low", contract.mid_low !== null ? contract.mid_low.toFixed(2) : "NULL"],
            ["Mid Close", contract.mid_close !== null ? contract.mid_close.toFixed(2) : "NULL"],
            ["LTP Close", contract.ltp_close !== null ? contract.ltp_close.toFixed(2) : "NULL"],
            ["Spread Avg", contract.spread_avg !== null ? contract.spread_avg.toFixed(2) : "NULL"],
            ["Best Bid", contract.best_bid !== null ? contract.best_bid.toFixed(2) : "NULL"],
            ["Best Ask", contract.best_ask !== null ? contract.best_ask.toFixed(2) : "NULL"],
            ["Bid Qty", contract.best_bid_qty !== null ? contract.best_bid_qty.toString() : "NULL"],
            ["Ask Qty", contract.best_ask_qty !== null ? contract.best_ask_qty.toString() : "NULL"],
            ["Ticks", contract.tick_count !== null ? contract.tick_count.toString() : "NULL"],
        ];

        const metricsContainer = document.createElement("div");
        metricsContainer.style.paddingLeft = "6px";

        metrics.forEach(([label, value]) => {
            const row = document.createElement("div");
            row.style.display = "flex";
            row.style.justifyContent = "space-between";
            row.style.padding = "2px 0";

            const labelSpan = document.createElement("span");
            labelSpan.style.color = "#666";
            labelSpan.innerText = label;

            const valueSpan = document.createElement("span");
            valueSpan.style.color = "#bbb";
            valueSpan.style.fontWeight = "500";
            valueSpan.innerText = value;

            row.appendChild(labelSpan);
            row.appendChild(valueSpan);
            metricsContainer.appendChild(row);
        });

        card.appendChild(metricsContainer);
        panel.appendChild(card);
    });
};

// =============================================================================
// DASH CLIENTSIDE CALLBACK INTERFACES
// =============================================================================

window.dash_clientside = window.dash_clientside || {};
window.dash_clientside.clientside = Object.assign(window.dash_clientside.clientside || {}, {
    
    // Callback to load/update the hover snapshot data lookup map
    updateHoverLookup: function(hoverLookupStore) {
        if (!hoverLookupStore) return false;
        
        // Merge new hover entries into our global map
        Object.assign(window.QuantTerminal.hoverLookup, hoverLookupStore);
        
        // Reset loading lock
        window.QuantTerminal.isLoadingMore = false;
        return true;
    }
});
