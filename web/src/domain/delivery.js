export function receiptStatus(delivery) {
  const receipt = delivery?.receipt;
  return delivery?.status === 'success' && receipt?.receipt_id && ['simulated','sent'].includes(receipt.status)
    ? receipt.status : null;
}

export function deliveryLabel(delivery) {
  if (!delivery) return '未推送';
  if (delivery.status === 'success') {
    return {sent:'推送成功',simulated:'模拟推送成功'}[receiptStatus(delivery)] || '回执不完整，需核实';
  }
  return {failed:'推送失败，可重试',sending:'正在发送，等待回执',unknown:'结果未知，需核实'}[delivery.status] || '状态待核实';
}
