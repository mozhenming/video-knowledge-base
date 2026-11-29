import { ElMessageBox } from 'element-plus'

/** prompt 封装：取消/关闭返回 null（不再抛错） */
export async function safePrompt(...args: Parameters<typeof ElMessageBox.prompt>): Promise<string | null> {
  try {
    const { value } = await ElMessageBox.prompt(...args)
    return value ?? null
  } catch {
    return null // 用户取消/关闭
  }
}

/** confirm 封装：确认返回 true；取消/关闭返回 false */
export async function safeConfirm(...args: Parameters<typeof ElMessageBox.confirm>): Promise<boolean> {
  try {
    await ElMessageBox.confirm(...args)
    return true
  } catch {
    return false
  }
}
