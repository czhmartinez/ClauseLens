/**
 * 上传体积预检。
 *
 * 后端 `read_upload`（backend/app/api/contracts.py）才是权威闸门，超限一律 413；
 * 这里只是省掉一次「传满 50MB 才被告知超限」的等待。**两个数字必须保持一致**——
 * 后端配置项是 `settings.max_upload_mb`，改那边记得同步这里。
 */
export const MAX_UPLOAD_MB = 50;

/** 超限返回中文提示，合规返回 null（直接喂给 setErr）。 */
export function checkUploadSize(file: File): string | null {
  const mb = file.size / 1024 / 1024;
  if (mb <= MAX_UPLOAD_MB) return null;
  return `文件过大（${mb.toFixed(1)} MB），单个文件上限 ${MAX_UPLOAD_MB} MB。请压缩、拆分后分批上传，或降低扫描分辨率。`;
}
