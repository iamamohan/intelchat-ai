"use client"

import * as React from "react"
import { useTheme } from "next-themes"
import { Sun, Moon, Laptop, Menu, Settings, FileText, Files, X } from "lucide-react"
import { useUIStore } from "@/store/useUIStore"
import { useUploadStore } from "@/store/useUploadStore"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
} from "@/components/ui/dropdown-menu"

export function Header() {
  const { theme, setTheme } = useTheme()
  const { isSidebarOpen, setSidebarOpen, setSettingsOpen } = useUIStore()
  const { documents, selectedDocumentIds, removeSelectedDocument, clearDocumentSelection } = useUploadStore()
  const [mounted, setMounted] = React.useState(false)

  const selectedDocs = documents.filter(d => selectedDocumentIds.includes(d.document_id))

  React.useEffect(() => {
    const timer = setTimeout(() => setMounted(true), 0)
    return () => clearTimeout(timer)
  }, [])

  return (
    <header className="sticky top-0 z-30 w-full bg-background px-4 sm:px-6 h-14 flex items-center justify-between">
      {/* Left side: Mobile Drawer Toggler & Title */}
      <div className="flex items-center gap-3">
        {/* Hamburger toggle */}
        <Button
          variant="ghost"
          size="icon"
          onClick={() => setSidebarOpen(!isSidebarOpen)}
          className="size-9 text-muted-foreground hover:text-foreground cursor-pointer -ml-2"
          aria-label="Toggle Navigation Drawer"
        >
          <Menu className="size-5" />
        </Button>

        {/* Title and Document */}
        <div className="flex items-center gap-3">
          <span className="font-semibold text-[15px] text-foreground tracking-tight hidden md:inline-block">
            IntelChat
          </span>
          {selectedDocs.length === 1 && (
            <div className="hidden sm:flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-primary/10 border border-primary/20 text-[12px] font-medium text-primary select-none max-w-[240px]">
              <FileText className="size-3.5 shrink-0" />
              <span className="truncate">{selectedDocs[0].original_filename}</span>
              <button
                type="button"
                onClick={clearDocumentSelection}
                className="ml-0.5 rounded hover:bg-primary/20 p-0.5 cursor-pointer"
                aria-label="Clear document selection"
              >
                <X className="size-3" />
              </button>
            </div>
          )}
          {selectedDocs.length > 1 && (
            <div className="hidden sm:flex items-center gap-1.5">
              <DropdownMenu>
                <DropdownMenuTrigger
                  render={
                    <button
                      type="button"
                      className="flex items-center gap-1.5 px-2.5 py-1 rounded-md bg-primary/10 border border-primary/20 text-[12px] font-medium text-primary hover:bg-primary/15 transition-colors cursor-pointer"
                    >
                      <Files className="size-3.5 shrink-0" />
                      <span>{selectedDocs.length} documents selected</span>
                    </button>
                  }
                />
                <DropdownMenuContent align="start" className="w-64 bg-surface border-border/80 rounded-xl shadow-md p-1">
                  {selectedDocs.map(doc => (
                    <DropdownMenuItem
                      key={doc.document_id}
                      onClick={() => removeSelectedDocument(doc.document_id)}
                      className="flex items-center justify-between gap-2 text-[12px] text-foreground cursor-pointer"
                    >
                      <span className="truncate">{doc.original_filename}</span>
                      <X className="size-3.5 shrink-0 text-muted-foreground hover:text-error" />
                    </DropdownMenuItem>
                  ))}
                  <DropdownMenuItem
                    onClick={clearDocumentSelection}
                    className="text-[12px] text-muted-foreground hover:text-foreground border-t border-border/50 mt-1 pt-1.5 cursor-pointer justify-center"
                  >
                    Clear selection (All Documents)
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            </div>
          )}
        </div>
      </div>

      {/* Right side: Tools + settings + theme */}
      <div className="flex items-center gap-1">
        {/* Theme Toggle Dropdown */}
        {mounted && (
          <DropdownMenu>
            <Tooltip>
              <TooltipTrigger
                render={
                  <DropdownMenuTrigger
                    render={
                      <Button
                        variant="ghost"
                        size="icon"
                        className="size-8 text-muted-foreground hover:bg-surface hover:text-foreground cursor-pointer rounded-lg"
                        aria-label="Select theme options"
                      >
                        {theme === "dark" ? (
                          <Moon className="size-4 transition-all" />
                        ) : theme === "light" ? (
                          <Sun className="size-4 transition-all" />
                        ) : (
                          <Laptop className="size-4 transition-all" />
                        )}
                      </Button>
                    }
                  />
                }
              />
              <TooltipContent>Theme options</TooltipContent>
            </Tooltip>

            <DropdownMenuContent align="end" className="w-36 bg-surface border-border/80 rounded-xl shadow-sm">
              <DropdownMenuItem onClick={() => setTheme("dark")} className="flex items-center gap-2 text-[12px] text-foreground cursor-pointer focus:bg-sidebar-accent">
                <Moon className="size-3.5" /> Dark
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => setTheme("light")} className="flex items-center gap-2 text-[12px] text-foreground cursor-pointer focus:bg-sidebar-accent">
                <Sun className="size-3.5" /> Light
              </DropdownMenuItem>
              <DropdownMenuItem onClick={() => setTheme("system")} className="flex items-center gap-2 text-[12px] text-foreground cursor-pointer focus:bg-sidebar-accent">
                <Laptop className="size-3.5" /> System
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        )}

        {/* Settings Toggle Shortcut */}
        <Tooltip>
          <TooltipTrigger
            render={
              <Button
                variant="ghost"
                size="icon"
                onClick={() => setSettingsOpen(true)}
                className="size-8 text-muted-foreground hover:bg-surface hover:text-foreground cursor-pointer rounded-lg"
              >
                <Settings className="size-4" />
              </Button>
            }
          />
          <TooltipContent>Settings</TooltipContent>
        </Tooltip>
      </div>
    </header>
  )
}
