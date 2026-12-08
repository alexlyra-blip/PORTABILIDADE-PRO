"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

export default function Home() {
  const router = useRouter();

  useEffect(() => {
    const hasSession = Boolean(localStorage.getItem("token") && localStorage.getItem("user"));
    router.replace(hasSession ? "/simulador" : "/login");
  }, [router]);

  return null;
}
