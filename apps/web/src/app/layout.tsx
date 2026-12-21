import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = { title: "SpecForge · 研发工作台", description: "规范检索、受控变更和可追溯验证" };

export default function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="zh-CN"><body>{children}</body></html>;
}
