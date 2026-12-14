import {asSource,editionUrl,type Entry,type Start} from './records'
import {newSheet} from './sheets/workbook'
import {fields,type CaseData} from './budgetBridge'

export function budgetWorkbook(project:string,p:CaseData,doc:Entry):Start{
  const sheet=newSheet('年度资金复核')
  sheet.widths={0:216,1:158,2:158,3:160,4:485}
  sheet.freezeRows=1
  const source={title:doc.title,ref:doc.digest+' · v'+doc.revision,url:new URL(editionUrl(project,doc.id,doc.revision),location.origin).href}
  sheet.sources=[source]
  const row=(r:number,values:(string|null)[],kind:'input'|'formula'|'title'='input')=>{
    values.forEach((v,i)=>{
      if(v===null||v==='')return
      const key='ABCDE'[i]+r
      const literal=kind==='title'||i===0||i===4
      const formula=!literal&&kind==='formula'
      sheet.cells[key]={raw:v,kind:formula?'formula':'input',literal,source:!formula&&!literal?source:undefined,
        format:kind==='title'?{bold:true,fill:'#1D3B5C',color:'#FFFFFF'}:literal?{align:'left'}:
          {number:'number',decimals:3,fill:formula?'#F1F6FB':'#E4F4FF',color:formula?'#183D60':'#10529F'}}
    })
  }
  const [a,b]=p.versions
  row(1,[p.year+'E · 亿美元',a.title,b.title,'B 方案减 A 方案','蓝底为输入。仅修改数值，保留原口径。'],'title')
  row(2,['现金购建支出',a.cap,b.cap])
  row(3,['经营现金流',a.oc,b.oc])
  row(4,['内部现金缺口','=IF(COUNT(B2:B3)=2,B2-B3,"待核")','=IF(COUNT(C2:C3)=2,C2-C3,"待核")','=IF(COUNT(B4:C4)=2,C4-B4,"待核")','正数为缺口，负数为余量。'],'formula')
  row(5,['缺口变化归因','算式','金额',null,'方案 B 相对 A'],'title')
  row(6,['购建变化',null,'=C2-B2'],'formula')
  row(7,['经营现金变化',null,'=B3-C3'],'formula')
  row(8,['校验差额',null,'=D4-C6-C7',null,'应为零。'],'formula')
  row(9,['上年缺口','输入','方案 A 变化','方案 B 变化','变化为正表示比上年恶化。'],'title')
  ;[p.prior,p.second].forEach((v,i)=>{
    const n=10+i
    row(n,['基期'+(i+1),v||null,null,null,v?'固定基期':'待核，不推算'])
    if(v)row(n,[null,null,'=B4-B'+n,'=C4-B'+n],'formula')
  })
  row(13,['追加项目',p.versions[p.side].title,null,null,'增量口径。空白项待核，明确无影响填 0。'],'title')
  fields.forEach(([name,u,note],i)=>row(14+i,[name+'（'+u+'）',p.values[i],null,null,note]))
  const col=p.side===0?'B':'C'
  row(24,['追加后的试算','亿美元',null,null,'须填齐九项，客户直购与租赁不能重叠。'],'title')
  const calc=(n:number,name:string,formula:string)=>row(n,[name,'=IF(AND(COUNT(B14:B22)=9,COUNT('+col+'2:'+col+'3)=2),IF(AND(B14>=0,ROUND(B14,0)=B14,B15>=0,B16>=0,B17>=0,B18>=0,B21>=0,B22>=0,B14*B15/10000+B16-B17-B18>=MAX(0,B19),'+col+'2+B14*B15/10000+B16-B17-B18-B19+B20>=0),'+formula+',"核对输入"),"待核")'],'formula')
  calc(25,'设备与工程投入','B14*B15/10000+B16')
  calc(26,'新增现金购建','B25-B17-B18-B19+B20')
  calc(27,'购建付现',col+'2+B26')
  calc(28,'经营现金',col+'3+B21-B22')
  calc(29,'调整后缺口','B27-B28')
  calc(30,'比原方案变化','B29-'+col+'4')
  calc(31,'覆盖所需新增经营回款','MAX(0,B27-'+col+'3+B22)')
  return {kind:'sheet',values:{title:p.name+'｜'+p.year+' 预算差异与付款压力表',category:'资金试算',
    brief:'源自年度复核初稿。蓝底为可编辑假设，缺口按购建减经营现金列示。',links:[p.subject,doc.id],sources:[asSource(doc)]},
    data:{format:'finsight.sheet.v1',active:sheet.id,sheets:[sheet]}}
}
