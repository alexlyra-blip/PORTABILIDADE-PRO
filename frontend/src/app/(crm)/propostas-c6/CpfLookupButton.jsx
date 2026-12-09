"use client";

import { useEffect, useState } from "react";
import { getStaticUrl } from "@/utils/api";

export default function CpfLookupButton({ onClick, disabled, loading }) {
  const [brand, setBrand] = useState({});
  const [failedLogo, setFailedLogo] = useState(null);

  useEffect(() => {
    function loadBrand() {
      try {
        const user = JSON.parse(localStorage.getItem("user")) || {};
        setBrand({
          primary: user.brand_color,
          secondary: user.sidebar_color_secondary || user.sidebar_color,
          accent: user.highlight_color,
          logo: getStaticUrl(user.logo_url || user.avatar_url),
        });
      } catch {
        setBrand({});
      }
    }
    loadBrand();
    window.addEventListener("user-updated", loadBrand);
    window.addEventListener("storage", loadBrand);
    return () => {
      window.removeEventListener("user-updated", loadBrand);
      window.removeEventListener("storage", loadBrand);
    };
  }, []);

  const primary = brand.primary || "#2563eb";
  return (
    <button type="button" onClick={onClick} disabled={disabled} aria-busy={loading}
      style={{
        "--cpf-primary": primary,
        "--cpf-secondary": brand.secondary || primary,
        "--cpf-accent": brand.accent || primary,
        backgroundImage: "linear-gradient(115deg, color-mix(in srgb, var(--cpf-primary) 46%, #101828), color-mix(in srgb, var(--cpf-secondary) 42%, #101828))",
      }}
      className="mt-2 inline-flex min-h-11 items-center gap-2.5 rounded-xl border border-[var(--cpf-accent)] px-3.5 py-1.5 text-xs font-bold tracking-wider text-white shadow-md transition-shadow enabled:hover:shadow-lg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--cpf-accent)] disabled:opacity-80">
      <span aria-hidden="true" className="grid size-7 place-items-center overflow-hidden rounded-lg bg-white/10">
        {loading ? <span className="size-4 rounded-full border-2 border-white/40 border-t-white motion-safe:animate-spin" />
          : brand.logo && failedLogo !== brand.logo
            ? <img src={brand.logo} alt="" className="size-full bg-white object-contain p-0.5" onError={() => setFailedLogo(brand.logo)} />
            : <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
                <circle cx="10.5" cy="10.5" r="6.5" /><path d="m16 16 5 5" />
              </svg>}
      </span>
      CONSULTA CPF
    </button>
  );
}
