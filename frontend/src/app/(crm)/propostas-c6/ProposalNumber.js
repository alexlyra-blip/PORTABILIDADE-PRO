"use client";

import { useRef, useState } from "react";

export default function ProposalNumber({ number }) {
  const numberRef = useRef(null);
  const [feedback, setFeedback] = useState("");

  async function copyNumber() {
    try {
      await navigator.clipboard.writeText(String(number));
      setFeedback("Número copiado.");
    } catch {
      const selection = window.getSelection();
      if (selection && numberRef.current) {
        const range = document.createRange();
        range.selectNodeContents(numberRef.current);
        selection.removeAllRanges();
        selection.addRange(range);
      }
      setFeedback("Copie o número manualmente.");
    }
  }

  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <button
        type="button"
        onClick={copyNumber}
        aria-label={`Copiar número da proposta ${number}`}
        className="inline-flex items-center gap-2 rounded-lg border border-blue-200 bg-blue-50 px-3 py-1.5 text-blue-900 hover:bg-blue-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 dark:border-blue-700 dark:bg-blue-950 dark:text-blue-100 dark:hover:bg-blue-900"
      >
        <strong className="text-base tabular-nums">Nº <span ref={numberRef} className="select-text">{number}</span></strong>
        <span className="text-xs font-semibold">Copiar</span>
      </button>
      <span className="text-xs" role="status">{feedback}</span>
    </span>
  );
}
