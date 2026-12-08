"use client";

import { useEffect, useState } from "react";
import { Icons } from "@/components/Icons";

const pageSize = 20;

export function useFinanceHistoryPagination<T>(records: readonly T[]) {
  const [selectedPage, setSelectedPage] = useState(1);
  const total = records.length;
  const pageCount = Math.max(1, Math.ceil(total / pageSize));
  const page = Math.min(selectedPage, pageCount);
  const start = (page - 1) * pageSize;

  useEffect(() => {
    if (selectedPage > pageCount) setSelectedPage(pageCount);
  }, [selectedPage, pageCount]);

  return {
    items: records.slice(start, start + pageSize),
    reset: () => setSelectedPage(1),
    pagination: { page, pageCount, start, total, onPageChange: setSelectedPage },
  };
}

type PaginationProps = {
  label: string;
  pagination: {
    page: number;
    pageCount: number;
    start: number;
    total: number;
    onPageChange: (page: number) => void;
  };
};

const control = "inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-100 disabled:opacity-40 disabled:hover:bg-white sm:px-3";

export default function FinanceHistoryPagination({ label, pagination }: PaginationProps) {
  const { page, pageCount, start, total, onPageChange } = pagination;
  if (!total) return null;

  return (
    <nav aria-label={label} className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 bg-slate-50 px-4 py-3 sm:px-5">
      <p className="text-sm text-slate-600" aria-live="polite">
        <strong className="text-slate-800">{start + 1}–{Math.min(start + pageSize, total)}</strong> de {total} registros
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={control} disabled={page === 1} onClick={() => onPageChange(page - 1)}>
          <Icons.ChevronLeft size={16} aria-hidden="true" /> Anterior
        </button>
        <span className="px-1 text-sm font-semibold text-slate-700" aria-current="page">Página {page} de {pageCount}</span>
        <button type="button" className={control} disabled={page === pageCount} onClick={() => onPageChange(page + 1)}>
          Próxima <Icons.ChevronRight size={16} aria-hidden="true" />
        </button>
      </div>
    </nav>
  );
}
