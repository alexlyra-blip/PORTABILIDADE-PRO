import { Icons } from "@/components/Icons";

export default function CpfLookupButton({ type = "button", onClick, disabled, loading, children = "Consultar" }) {
  return (
    <button type={type} onClick={onClick} disabled={disabled} aria-busy={loading} aria-label={children}
      className="h-14 px-8 bg-blue-600 hover:bg-blue-700 text-white font-black text-xs uppercase tracking-widest rounded-2xl transition-all disabled:opacity-50 disabled:cursor-not-allowed shadow-lg shadow-blue-500/30 flex items-center justify-center gap-2 w-full md:w-auto">
      {loading ? <Icons.Loader2 className="motion-safe:animate-spin" /> : <><Icons.Search size={18} />{children}</>}
    </button>
  );
}
