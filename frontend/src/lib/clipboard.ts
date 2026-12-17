/** Files carried by a paste event (screenshots, or files copied in the file manager). */
export function filesFromClipboard(data: DataTransfer): File[] {
  return Array.from(data.files).map((file, i) =>
    // Every pasted screenshot is called "image.png"; give each a unique name
    /^image\.\w+$/i.test(file.name)
      ? new File([file], `screenshot_${Date.now()}_${i}.${file.name.split(".").pop()}`, {
          type: file.type,
        })
      : file
  )
}
