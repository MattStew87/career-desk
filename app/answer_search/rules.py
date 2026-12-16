"""Only explicit, tightly scoped user facts can bypass model reasoning."""
import re
from ..location_policy import allowed_office


def direct(question,company,profile,rows):
    q=question.casefold().strip(' *?.')
    for row in rows:
        saved=row['question'].strip()
        if row['answer'].casefold()=='no':
            prior=re.fullmatch(r'Have you ever worked for or been employed by any company other than (.+)\?',saved,re.I)
            if prior and company and re.fullmatch(
                    r'have you (?:ever |previously )?(?:worked (?:for|at)|been employed by) (?:us|our company|'+re.escape(company.casefold())+r')(?: before)?',q):
                names=re.split(r', | and ',prior[1].casefold())
                if any(company.lower() in name or name in company.lower() or
                       set(company.lower().split()) & set(name.split()) for name in names):continue
                return dict(row,question=question,answer='No')
            move=re.fullmatch(r'(?:would you|are you (?:willing|open) to) (?:move|relocate|commute) to ([a-z .,-]+?)(?: for this (?:role|position|job))?',q)
            if (move and 'relocate' in saved.lower() and 'outside' in saved.lower()
                    and 'only remote work' in saved.lower() and profile.get('remote_only')
                    and re.fullmatch(r'(?:austin|denver|seattle|new york(?: city)?|nyc|san francisco|(?:the )?bay area|chicago|los angeles|miami|dallas|atlanta|san jose|portland|san diego)(?:, [a-z]{2})?',move[1])
                    and not allowed_office({'location':move[1]},profile)):
                return dict(row,question=question,answer='No')
        if (re.fullmatch(r'are you (?:a )?(?:u\.?s\.?|united states) citizen',q)
                and re.fullmatch(r'i (?:am|have always been) a citizen of the united states\.?',row['answer'],re.I)):
            return dict(row,question=question,answer='Yes')
    return None
