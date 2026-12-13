import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "FDE Ops Workbench — Multi-Tenant Action & Writeback Console",
  description: "Enterprise Forward Deployed Engineering operational workbench with PostgreSQL RLS, Four-Eyes Dual-Control, and transactional ERP writeback.",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="pt-BR" className="dark">
      <body className="min-h-screen bg-slate-950 text-slate-100 antialiased">
        <a href="#main-content" className="skip-link">
          Ir para o conteúdo principal
        </a>
        {children}
      </body>
    </html>
  );
}
