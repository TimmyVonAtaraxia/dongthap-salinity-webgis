const aliases = { "#forecast": "#forecasts", "#future-forecast": "#forecasts", "#intake": "#data-quality", "#mapSection": "#observations", "#historySection": "#observations", "#mainContent": "#observations" };
location.replace("/workspace.html" + (aliases[location.hash] || location.hash || "#observations"));
