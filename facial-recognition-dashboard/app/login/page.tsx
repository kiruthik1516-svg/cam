"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { apiUrl } from "@/lib/api/config";
import { ShieldCheck, User, Lock, AlertCircle } from "lucide-react";

export default function LoginPage() {
  const [username, setUsername] = useState("admin");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [hydrated, setHydrated] = useState(false);

  useEffect(() => {
    setHydrated(true);
  }, []);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError("");

    try {
      const formData = new URLSearchParams();
      formData.append("username", username.trim());
      formData.append("password", password);

      const res = await fetch(apiUrl("/api/auth/login"), {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        credentials: "include",
        body: formData.toString(),
      });

      if (!res.ok) {
        let msg = "Invalid credentials";
        try {
          const errData = await res.json();
          if (errData.detail) msg = errData.detail;
        } catch {
          // fallback
        }
        throw new Error(msg);
      }

      const data = await res.json();
      // Store token, username, and role in localStorage for RBAC session.
      // (Only one token key: a second copy under "token" survived logout and kept the session alive.)
      localStorage.removeItem("token");
      localStorage.setItem("sentinel_token", data.access_token);
      localStorage.setItem("sentinel_username", data.username || username.trim());
      localStorage.setItem("sentinel_role", data.role || "viewer");
      if (data.user_id) {
        localStorage.setItem("sentinel_user_id", data.user_id);
      }

      // Hard-navigate so the AuthProvider re-mounts and syncFromStorage reads the
      // freshly written sentinel_role. router.push() is a soft nav that keeps the
      // React tree alive, so the AuthProvider's mount-time useEffect does NOT re-fire
      // and the old "viewer" fallback role remains visible in the top-nav badge.
      window.location.href = "/";
    } catch (err: unknown) {
      if (err instanceof Error) {
        setError(err.message);
      } else {
        setError("An unknown authentication error occurred.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="relative flex min-h-screen w-full items-center justify-center bg-black p-4 overflow-hidden">
      {/* Dynamic ambient radial backdrop */}
      <div className="absolute inset-0 bg-[radial-gradient(ellipse_80%_80%_at_50%_-20%,rgba(16,185,129,0.15),rgba(255,255,255,0))]" />
      <div className="absolute inset-0 bg-grid-white/[0.02] bg-[size:32px_32px]" />
      
      <Card className="z-10 w-full max-w-md border-border/80 bg-card/85 shadow-2xl backdrop-blur-2xl ring-1 ring-white/10 rounded-2xl">
        <CardHeader className="space-y-1.5 text-center pb-4">
          <div className="flex justify-center mb-2">
            <div className="rounded-2xl bg-emerald-500/10 p-3.5 ring-1 ring-emerald-500/30 shadow-lg shadow-emerald-500/10">
              <ShieldCheck className="h-8 w-8 text-emerald-400" />
            </div>
          </div>
          <div className="inline-flex items-center justify-center gap-1.5 mx-auto">
            <CardTitle className="text-2xl font-extrabold tracking-tight text-foreground">SENTINEL</CardTitle>
            <span className="font-mono text-[10px] font-bold px-1.5 py-0.5 rounded bg-emerald-500/15 text-emerald-400 border border-emerald-500/30">
              v3.0
            </span>
          </div>
          <CardDescription className="text-xs text-muted-foreground">
            Physical AI & Autonomous Computer Vision Operations Console
          </CardDescription>
        </CardHeader>
        <form onSubmit={handleLogin} data-hydrated={hydrated ? "true" : "false"}>
          <CardContent className="space-y-4">
            <div className="space-y-2">
              <Label htmlFor="username" className="text-xs font-semibold flex items-center gap-1.5">
                <User className="h-3.5 w-3.5 text-muted-foreground" /> Username / Operator ID
              </Label>
              <Input
                id="username"
                type="text"
                placeholder="admin"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
                autoComplete="username"
                className="bg-black/50 font-mono text-sm h-10 border-border/80"
              />
            </div>

            <div className="space-y-2">
              <Label htmlFor="password" className="text-xs font-semibold flex items-center gap-1.5">
                <Lock className="h-3.5 w-3.5 text-muted-foreground" /> Access Secret
              </Label>
              <Input
                id="password"
                type="password"
                placeholder="••••••••"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                autoComplete="current-password"
                className="bg-black/50 text-sm h-10 border-border/80"
              />
            </div>

            {error && (
              <div className="flex items-center gap-2 rounded-md border border-destructive/40 bg-destructive/15 p-2.5 text-xs font-medium text-destructive">
                <AlertCircle className="h-4 w-4 shrink-0" />
                <span>{error}</span>
              </div>
            )}

            <div className="rounded-lg border border-border/50 bg-muted/30 p-2.5 text-[11px] text-muted-foreground">
              <span className="font-semibold text-foreground">Role Permissions:</span>
              <ul className="mt-1 list-disc pl-4 space-y-0.5 font-mono text-[10px]">
                <li><span className="text-primary font-semibold">admin:</span> Full system management, user accounts & edge keys</li>
                <li><span className="text-info font-semibold">operator:</span> Vector enrollment, camera thresholds & alert handling</li>
                <li><span className="text-emerald-400 font-semibold">viewer:</span> Read-only monitoring & event observation</li>
              </ul>
            </div>
          </CardContent>
          <CardFooter className="pt-2">
            <Button 
              className="w-full font-bold h-11 text-sm shadow-lg bg-gradient-to-r from-emerald-600 via-teal-600 to-emerald-700 hover:from-emerald-500 hover:to-teal-500 text-white cursor-pointer" 
              type="submit" 
              disabled={loading || !hydrated}
            >
              {loading ? "Authenticating..." : "Establish Enterprise Connection"}
            </Button>
          </CardFooter>
        </form>
      </Card>
    </div>
  );
}
