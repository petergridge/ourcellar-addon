async function RequestModal() {
    const url = `cellar/request/modal/`;

    const response = await fetch(url, {
        method: "POST",
        credentials: "same-origin",
        headers: {
            "X-Requested-With": "XMLHttpRequest",
            "X-CSRFToken": getCookie('csrftoken'),
        },
        body: JSON.stringify({})
    });
    if (!response.ok) {
        throw new Error("Unable to load the reservation case.");
    }
    const data = await response.json();

    const container = document.getElementById("carthtml");
    container.replaceChildren();
    if (data.cart.length > 0) {
        const table = document.createElement("table");
        table.className = "table table-striped";
        const header = table.createTHead().insertRow();
        for (const label of ["Name", "Year", "Volume"]) {
            const cell = document.createElement("th");
            cell.textContent = label;
            header.append(cell);
        }
        const body = table.createTBody();
        for (const item of data.cart) {
            const row = body.insertRow();
            for (const value of [item.name, item.year, item.volume]) {
                row.insertCell().textContent = value;
            }
        }
        container.append(table);
    }

    bootstrap.Modal.getOrCreateInstance(document.getElementById("cartmodal")).show();
}