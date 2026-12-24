import { NextResponse, type NextRequest } from "next/server";
import { authenticate } from "@/server/identity";

export function proxy(request: NextRequest) {
  const privateHeaders = { "Cache-Control": "private, no-store" };
  const host = request.headers.get("host") ?? "";
  if (request.nextUrl.protocol !== "https:" && !/^(localhost|127\.0\.0\.1|\[::1\])(:\d+)?$/i.test(host)) {
    return new NextResponse("HTTPS required.", { status: 403, headers: privateHeaders });
  }
  const user = authenticate(request.headers.get("authorization"));
  if (!user) return new NextResponse("Authentication required.", {
    status: 401, headers: { ...privateHeaders, "WWW-Authenticate": 'Basic realm="AEGIS"' },
  });
  const path = request.nextUrl.pathname;
  const mission = /^\/missions\/([^/]+)/.exec(path)?.[1];
  const denied = () => new NextResponse("Access denied.", { status: 403, headers: privateHeaders });
  if (mission && !user.read.has(mission)) return denied();
  if (/^\/(analyst|evaluations|simulation)(\/|$)/.test(path)) {
    const selected = request.nextUrl.searchParams.get("mission");
    if (!user.operator || (selected !== null && !user.operate.has(selected))) return denied();
  }
  if (!["GET", "HEAD"].includes(request.method)) {
    const origin = request.headers.get("origin");
    if (!user.operator || !origin || origin !== request.nextUrl.protocol + "//" + host) {
      return denied();
    }
  }
  const response = NextResponse.next();
  response.headers.set("Cache-Control", privateHeaders["Cache-Control"]);
  return response;
}

export const config = { matcher: ["/((?!_next/static/|_next/image/|favicon\\.ico$).*)"] };
