export type PublishedPay={
  salary_min?:number|null; salary_max?:number|null; currency?:string; salary_period?:string;
};

const amount=new Intl.NumberFormat('en-US',{maximumFractionDigits:2});

export function pay({salary_min:low,salary_max:high,currency,salary_period:period}:PublishedPay){
  if(!low&&!high)return '';
  const unit=currency==='USD'?'$':currency?currency+' ':'';
  const format=(n:number)=>unit+amount.format(n);
  const range=low&&high?(low===high?format(low):format(low)+' – '+format(high)):
    low?'From '+format(low):'Up to '+format(high!);
  return period&&period!=='unknown'?range+' / '+period:range;
}
