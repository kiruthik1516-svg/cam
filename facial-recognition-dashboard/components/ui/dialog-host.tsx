'use client'

import * as React from 'react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog'
import { settleDialog, useActiveDialog, type DialogRequest } from '@/lib/dialogs'

/** Renders confirmAction() / promptText() requests. Mounted once in Providers. */
export function DialogHost() {
  const active = useActiveDialog()
  if (!active) return null
  // key: a queued second request must mount fresh state, not reuse the first one's.
  return active.kind === 'confirm' ? (
    <ConfirmRequest key={active.id} request={active} />
  ) : (
    <PromptRequest key={active.id} request={active} />
  )
}

function ConfirmRequest({ request }: { request: Extract<DialogRequest, { kind: 'confirm' }> }) {
  const { title, description, confirmLabel = 'Confirm', cancelLabel = 'Cancel', destructive } = request.options
  const answer = (ok: boolean) => {
    request.resolve(ok)
    settleDialog(request.id)
  }
  return (
    <Dialog open onOpenChange={(open) => !open && answer(false)}>
      <DialogContent showCloseButton={false} className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {description ? <DialogDescription>{description}</DialogDescription> : null}
        </DialogHeader>
        <DialogFooter>
          <Button type="button" variant="outline" onClick={() => answer(false)}>
            {cancelLabel}
          </Button>
          <Button
            type="button"
            variant={destructive ? 'destructive' : 'default'}
            onClick={() => answer(true)}
          >
            {confirmLabel}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

function PromptRequest({ request }: { request: Extract<DialogRequest, { kind: 'prompt' }> }) {
  const { title, description, label = title, initialValue = '', confirmLabel = 'Save', cancelLabel = 'Cancel' } =
    request.options
  const [value, setValue] = React.useState(initialValue)
  const inputId = React.useId()
  const answer = (result: string | null) => {
    request.resolve(result)
    settleDialog(request.id)
  }
  const submit = () => {
    const trimmed = value.trim()
    if (trimmed) answer(trimmed)
  }
  return (
    <Dialog open onOpenChange={(open) => !open && answer(null)}>
      <DialogContent showCloseButton={false} className="sm:max-w-md">
        <form
          className="grid gap-4"
          onSubmit={(e) => {
            e.preventDefault()
            submit()
          }}
        >
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            {description ? <DialogDescription>{description}</DialogDescription> : null}
          </DialogHeader>
          <div className="grid gap-1.5">
            <Label htmlFor={inputId}>{label}</Label>
            <Input id={inputId} autoFocus value={value} onChange={(e) => setValue(e.target.value)} />
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => answer(null)}>
              {cancelLabel}
            </Button>
            <Button type="submit" disabled={!value.trim()}>
              {confirmLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
