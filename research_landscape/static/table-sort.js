(() => {
  const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });

  function compareValues(left, right, type) {
    if (type === "date") {
      return left.localeCompare(right);
    }
    return collator.compare(left, right);
  }

  function sortTable(table, key, direction) {
    const headers = Array.from(table.querySelectorAll("thead th"));
    const columnIndex = headers.findIndex((header) => {
      const button = header.querySelector(".sort-button");
      return button && button.dataset.sortKey === key;
    });
    if (columnIndex < 0) {
      return;
    }

    const type = headers[columnIndex].dataset.sortType || "text";
    const tbody = table.tBodies[0];
    if (!tbody) {
      return;
    }

    const rows = Array.from(tbody.rows).map((row, index) => {
      const cell = row.cells[columnIndex];
      const value = cell ? (cell.dataset.sortValue ?? cell.textContent.trim()) : "";
      return { row, index, value };
    });
    const factor = direction === "asc" ? 1 : -1;

    rows.sort((left, right) => {
      if (!left.value && !right.value) {
        return left.index - right.index;
      }
      if (!left.value) {
        return 1;
      }
      if (!right.value) {
        return -1;
      }
      const result = compareValues(left.value, right.value, type);
      return result === 0 ? left.index - right.index : result * factor;
    });

    rows.forEach(({ row }) => tbody.appendChild(row));
    headers.forEach((header, index) => {
      if (index === columnIndex) {
        header.setAttribute("aria-sort", direction === "asc" ? "ascending" : "descending");
      } else {
        header.setAttribute("aria-sort", "none");
      }
    });
  }

  document.querySelectorAll("table[data-sortable]").forEach((table) => {
    let activeKey = table.dataset.defaultSort || "date";
    let activeDirection = table.dataset.defaultDirection === "asc" ? "asc" : "desc";

    table.querySelectorAll("thead .sort-button").forEach((button) => {
      button.addEventListener("click", () => {
        const key = button.dataset.sortKey;
        if (key === activeKey) {
          activeDirection = activeDirection === "asc" ? "desc" : "asc";
        } else {
          activeKey = key;
          activeDirection = key === "date" ? "desc" : "asc";
        }
        sortTable(table, activeKey, activeDirection);
      });
    });

    sortTable(table, activeKey, activeDirection);
  });
})();
