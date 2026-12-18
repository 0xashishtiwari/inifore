"use client";

import { useState } from "react";

import Link from "next/link";

import { ChevronDown, LogOut, Settings } from "lucide-react";

import { LogoutConfirmationDialog } from "@/components/layout/logout-button";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuGroup,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import type { UserResponse } from "@/types/api";

export function UserMenu({ user }: { user: UserResponse }) {
  const [logoutOpen, setLogoutOpen] = useState(false);

  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger
          render={
            <Button type="button" variant="ghost" size="sm" className="max-w-[220px]">
              <span className="truncate">{user.email}</span>
              <ChevronDown aria-hidden />
            </Button>
          }
        />
        <DropdownMenuContent align="end" className="w-56">
          {/* Base UI requires GroupLabel to live inside a Menu.Group
              (MenuGroupContext) — without it, opening the menu throws. */}
          <DropdownMenuGroup>
            <DropdownMenuLabel className="truncate">{user.email}</DropdownMenuLabel>
          </DropdownMenuGroup>
          <DropdownMenuSeparator />
          <DropdownMenuItem render={<Link href="/dashboard/settings" />}>
            <Settings aria-hidden />
            Settings
          </DropdownMenuItem>
          <DropdownMenuItem onClick={() => setLogoutOpen(true)}>
            <LogOut aria-hidden />
            Sign out
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <LogoutConfirmationDialog open={logoutOpen} onOpenChange={setLogoutOpen} />
    </>
  );
}
