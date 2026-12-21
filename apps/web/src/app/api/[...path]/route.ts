import type { NextRequest } from "next/server";

export const dynamic = "force-dynamic";
type RouteContext = { params: Promise<{ path: string[] }> };

async function proxy(request: NextRequest, context: RouteContext) {
  const { path } = await context.params;
  if (path.some((part) => part === "." || part === ".." || /[\/\\]/.test(part))) {
    return new Response("Invalid API path", { status: 400 });
  }
  const backend = (process.env.SF_BACKEND_URL || "http://127.0.0.1:8010").replace(/\/$/, "");
  const headers = new Headers();
  for (const name of ["authorization", "content-type", "last-event-id", "accept"]) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  try {
    const options: RequestInit & { duplex?: "half" } = {
      method: request.method, headers, signal: request.signal, cache: "no-store", redirect: "manual",
    };
    if (request.body) {
      options.body = request.body;
      options.duplex = "half";
    }
    const upstream = await fetch(`${backend}/api/${path.map(encodeURIComponent).join("/")}${request.nextUrl.search}`, options);
    const returned = new Headers();
    for (const name of ["content-type", "content-disposition", "cache-control", "x-accel-buffering"]) {
      const value = upstream.headers.get(name);
      if (value) returned.set(name, value);
    }
    return new Response(upstream.body, { status: upstream.status, headers: returned });
  } catch {
    return Response.json({ detail: "无法连接 SpecForge API" }, { status: 502 });
  }
}

export const GET = proxy;
export const POST = proxy;
export const PATCH = proxy;
